"""Shared Image Health diagnostic interpretation."""

from kim_translation import tr


def health_finding_category(check, message):
    """Return a stable category and readable interpretation.

    Unknown diagnostics retain their exact messages and are not
    combined with unrelated findings.
    """
    import re

    original = message.strip()
    text = original.casefold()

    if check == "metadata":
        if re.fullmatch(
            r"\[minor\]\s+odd offset for .+ tag 0x[0-9a-f]+ .+",
            original,
            re.IGNORECASE,
        ):
            return (
                "metadata_alignment",
                tr("Metadata alignment"),
                tr(
                    "Some metadata fields are stored at odd byte "
                    "offsets. Stricter metadata readers may object "
                    "to this representation. This does not by "
                    "itself establish damaged image data."
                ),
            )

        if (
            re.fullmatch(
                r"entries in .+ are out of order(?: \[x\d+\])?",
                text,
            )
            or re.fullmatch(
                r"tag id 0x[0-9a-f]+ .+ out of sequence in .+",
                text,
            )
        ):
            return (
                "metadata_order",
                tr("Metadata tag ordering"),
                tr(
                    "Some metadata directory entries are stored "
                    "outside their expected sequence. The issue "
                    "concerns metadata conformance and may affect "
                    "compatibility with stricter readers."
                ),
            )

        if (
            "requires exifversion" in text
            and "or higher" in text
        ):
            return (
                "exif_version",
                tr("EXIF version compatibility"),
                explain_health_finding(check, original),
            )

        if text.startswith("non-standard format"):
            return (
                "metadata_field_type",
                tr("Nonstandard metadata field types"),
                tr(
                    "One or more metadata fields use a data type "
                    "different from the specification. Their "
                    "interpretation may vary between applications."
                ),
            )

        if re.fullmatch(
            r"(?:\[minor\]\s+)?unknown app[0-9]+ segment",
            text,
        ):
            return (
                "metadata_application_segment",
                tr("Unrecognized JPEG application segments"),
                explain_health_finding(check, original),
            )

        if text.startswith("missing required"):
            return (
                "metadata_missing_declarations",
                tr("Missing metadata declarations"),
                tr(
                    "One or more metadata fields required by the "
                    "format specification were not found. "
                    "See the technical diagnostics for the "
                    "specific declarations."
                ),
            )

        if (
            text.startswith("[minor] unknown value for")
            or text.startswith("unknown value for")
        ):
            return (
                "metadata_unknown_value",
                tr("Unrecognized metadata values"),
                tr(
                    "The metadata validator does not recognize "
                    "one or more field values. Their intended "
                    "meaning cannot be established from this "
                    "diagnostic alone."
                ),
            )

        if (
            "is not allowed in jpeg" in text
            and ("imagewidth" in text or "imageheight" in text)
        ):
            return (
                "metadata_dimension_declaration",
                tr("Nonstandard image dimension declarations"),
                explain_health_finding(check, original),
            )

    if check == "metadata":
        if re.fullmatch(
            r"\[minor\]\s+unrecognized makernotes",
            text,
        ):
            return (
                "makernotes_unrecognized",
                tr("Unrecognized camera-specific metadata"),
                tr(
                    "The available metadata reader does not "
                    "recognize some manufacturer-specific data. "
                    "This does not establish damaged image data."
                ),
            )

        if re.fullmatch(
            r"\[minor\]\s+possibly incorrect maker notes offsets.*",
            text,
        ):
            return (
                "makernotes_offsets",
                tr("Possible camera metadata offset problems"),
                tr(
                    "The validator reports potentially incorrect "
                    "references within manufacturer-specific "
                    "metadata. Automatic repair is not supported."
                ),
            )

        if re.fullmatch(
            r"\[minor\]\s+xmp is missing xpacket wrapper",
            text,
        ):
            return (
                "xmp_wrapper",
                tr("Missing XMP packet wrapper"),
                tr(
                    "The XMP representation lacks its customary "
                    "packet wrapper. Compatibility with some "
                    "metadata applications may differ."
                ),
            )

        if re.fullmatch(
            r"\[minor\]\s+non-standard .+ tag 0x[0-9a-f]+.*",
            text,
        ):
            return (
                "metadata_nonstandard_tag",
                tr("Nonstandard metadata tags"),
                tr(
                    "The metadata contains tag declarations "
                    "outside the expected specification."
                ),
            )

        if re.fullmatch(
            r"\[minor\]\s+odd offset for .+ tag 0x[0-9a-f]+(?: .*)?",
            text,
        ):
            return (
                "metadata_alignment",
                tr("Metadata alignment"),
                tr(
                    "Metadata fields use odd byte offsets. "
                    "This is an alignment conformance issue."
                ),
            )

        if re.fullmatch(
            r"\[minor\]\s+not decoding some large array.*",
            text,
        ):
            return (
                "metadata_large_array",
                tr("Large metadata arrays not inspected"),
                tr(
                    "The metadata reader skipped some large "
                    "arrays. Complete validation of those "
                    "arrays has not been established."
                ),
            )

    return (
        "exact:" + original,
        original,
        "",
    )


def group_health_findings(records, include_coverage=False):
    """Group semantic issues and retain their original evidence."""
    grouped = {}

    allowed = {
        "warning", "advisory", "failed", "failure",
    }

    if include_coverage:
        allowed.update(("limited", "unchecked"))

    for record in records:
        path = record["path"]

        for check, result in record["checks"].items():
            findings = result.get("findings")

            if findings:
                entries = (
                    (item["severity"], item["message"])
                    for item in findings
                )
            else:
                entries = (
                    (result["status"], message)
                    for message in (
                        result.get("message", "").splitlines()
                        or [""]
                    )
                )

            for severity, message in entries:
                if severity not in allowed:
                    continue

                category, title, explanation = (
                    health_finding_category(check, message)
                )

                key = (check, severity, category)

                group = grouped.setdefault(key, {
                    "check": check,
                    "severity": severity,
                    "category": category,
                    "title": title,
                    "message": title,
                    "explanation": explanation,
                    "paths": set(),
                    "diagnostics": {},
                })

                group["paths"].add(path)

                group["diagnostics"].setdefault(
                    message, set()
                ).add(path)

    priority = {
        "failed": 0,
        "failure": 0,
        "warning": 1,
        "advisory": 2,
        "limited": 3,
        "unchecked": 4,
    }

    results = []

    for group in grouped.values():
        group["paths"] = tuple(sorted(group["paths"]))
        group["count"] = len(group["paths"])

        group["diagnostics"] = {
            message: tuple(sorted(paths))
            for message, paths in sorted(
                group["diagnostics"].items()
            )
        }

        results.append(group)

    return sorted(
        results,
        key=lambda item: (
            priority[item["severity"]],
            -item["count"],
            item["check"],
            item["title"],
        ),
    )


def explain_health_finding(check, message):
    """Explain established diagnostics without inventing a repair."""
    if check != "metadata":
        return ""

    text = message.casefold()

    if (
        "requires exifversion" in text
        and "or higher" in text
    ):
        return tr(
            "The file contains a metadata field introduced in a "
            "newer EXIF specification than the version it declares. "
            "This does not by itself indicate damaged image pixels."
        )

    if (
        "unknown app" in text
        and "segment" in text
    ):
        return tr(
            "JPEG application segments can contain vendor-specific "
            "information. The metadata validator does not recognize "
            "this segment. Its presence alone does not establish damage."
        )

    if (
        "gpsaltituderef" in text
        and "non-standard format" in text
    ):
        return tr(
            "The altitude reference uses a field type different "
            "from the EXIF specification. The warning concerns "
            "metadata representation, not image decoding."
        )

    if (
        "missing required" in text
        and "gpsversionid" in text
    ):
        return tr(
            "The GPS metadata does not declare its specification "
            "version. Coordinates may still be readable."
        )

    if (
        "missing required" in text
        and "componentsconfiguration" in text
    ):
        return tr(
            "A required EXIF component-layout declaration is missing. "
            "The independent raster decoding result establishes "
            "whether the available decoder could read the image."
        )

    if (
        "is not allowed in jpeg" in text
        and ("imagewidth" in text or "imageheight" in text)
    ):
        return tr(
            "Image dimensions are declared in a metadata directory "
            "where the JPEG specification does not expect them. "
            "Compare the independent image properties result."
        )

    return ""


def metadata_warning_severity(message):
    """Classify only established metadata conformance advisories."""
    import re

    from kim_metadata_reader import auxiliary_metadata_diagnostic

    if auxiliary_metadata_diagnostic(message) == "unknown_app_segment":
        return "advisory"

    patterns = (
        r"ExifIFD tag 0x[0-9a-f]+ .+ requires ExifVersion [0-9]+ or higher",
        r"Non-standard format \(int16u\) for GPS 0x0005 GPSAltitudeRef",
        r"Missing required JPEG ExifIFD tag 0x9101 ComponentsConfiguration",
        r"Missing required JPEG GPS tag 0x0000 GPSVersionID",
        r"\[minor\] IFD[01] tag 0x010[01] Image(?:Width|Height) is not allowed in JPEG",
    )

    if any(
        re.fullmatch(pattern, message.strip(), re.IGNORECASE)
        for pattern in patterns
    ):
        return "advisory"

    category, _, _ = health_finding_category(
        "metadata", message
    )

    if category in (
        "metadata_alignment",
        "metadata_order",
    ):
        return "advisory"

    return "warning"


def summarize_health_checks(checks):
    """Count semantic findings, not repeated validator messages."""
    groups = group_health_findings([{
        "path": "",
        "checks": checks,
    }], include_coverage=True)

    return {
        "warnings": sum(
            item["severity"] == "warning"
            for item in groups
        ),
        "advisories": sum(
            item["severity"] == "advisory"
            for item in groups
        ),
        "failed": sum(
            item["severity"] in ("failed", "failure")
            for item in groups
        ),
        "limited": sum(
            result["status"] in ("limited", "unchecked")
            for result in checks.values()
        ),
    }


def write_health_html_report(
    stream, rows, *, inspection, complete,
    inspected, total, check_titles,
):
    """Write interpreted findings with original technical evidence."""
    from html import escape
    from collections import Counter

    def safe(value):
        return escape(str(value), quote=True)

    def write(value):
        stream.write(value)

    statuses = Counter(
        row["status"] for row in rows
    )

    limited = sum(
        row["coverage"] == "limited"
        for row in rows
    )

    groups = group_health_findings(
        rows, include_coverage=False
    )

    write(
        '<!doctype html><html lang="en"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,'
        'initial-scale=1">'
        '<title>KIMng Image Health</title>'
        '<style>'
        'body{font:15px system-ui,sans-serif;'
        'line-height:1.5;margin:2rem;'
        'background:#fafafa;color:#202124}'
        'main{max-width:1500px;margin:auto}'
        'h1,h2,h3{line-height:1.25}'
        'h1{margin-bottom:.3em}'
        'section{background:white;border:1px solid #ddd;'
        'padding:1rem;margin:1rem 0;border-radius:6px}'
        'table{border-collapse:collapse;width:100%}'
        'td,th{border-bottom:1px solid #ddd;'
        'padding:.65rem;text-align:left;vertical-align:top}'
        'th{background:#eee}'
        'details{margin:.6em 0}'
        'summary{cursor:pointer;font-weight:600}'
        '.muted{color:#606770}'
        '.path{overflow-wrap:anywhere}'
        '.technical{font-family:monospace;'
        'font-size:.85rem;white-space:pre-wrap;'
        'overflow-wrap:anywhere}'
        '.warning{color:#946200}'
        '.advisory,.limited{color:#256a9d}'
        '.failed,.failure{color:#b42318}'
        'a{color:#256a9d}'
        '@media print{body{margin:0;background:white}'
        'section{break-inside:avoid}}'
        '</style></head><body><main>'
        '<h1>KIMng Image Health</h1>'
    )

    write(
        '<p class="muted">'
        + safe(f"Inspection: {inspection}")
        + " · "
        + safe(f"{inspected:,}/{total:,} files inspected")
        + " · "
        + safe("Complete" if complete else "Incomplete")
        + '</p><nav>'
        '<a href="#summary">Summary</a> · '
        '<a href="#grouped">Grouped findings</a> · '
        '<a href="#images">Individual images</a>'
        '</nav>'
    )

    write('<section id="summary"><h2>Summary</h2>')

    write('<table><tr><th>Result</th><th>Images</th></tr>')

    for status, count in sorted(statuses.items()):
        write(
            "<tr><td>" + safe(status)
            + "</td><td>" + str(count)
            + "</td></tr>"
        )

    write(
        '</table><p><strong>Limited diagnostic coverage: '
        + str(limited)
        + '</strong> images. This may overlap health categories.'
        '</p></section>'
    )

    write(
        '<h2 id="grouped">Grouped findings</h2><p>'
        + safe(f"{len(groups):,} distinct finding categories")
        + '</p>'
    )

    if not groups:
        write("<p>No warnings, advisories or errors reported.</p>")

    for group in groups:
        level = group["severity"]

        write(
            "<section><h3>" + safe(group["title"])
            + '</h3><p class="' + safe(level) + '">'
            + safe(level.capitalize())
            + " · " + str(group["count"])
            + " affected images</p>"
        )

        if group["explanation"]:
            write(
                "<p>" + safe(group["explanation"]) + "</p>"
            )

        write(
            "<details><summary>Affected images ("
            + str(group["count"])
            + ")</summary><ul>"
        )

        for path in group["paths"]:
            write(
                '<li class="path">'
                + safe(path)
                + '</li>'
            )

        write(
            '</ul></details>'
            '<details><summary>Technical diagnostics ('
            + str(len(group["diagnostics"]))
            + ')</summary>'
        )

        for message, paths in group["diagnostics"].items():
            write(
                '<p class="technical">'
                + safe(message)
                + '</p><details><summary>'
                + str(len(paths))
                + ' affected images</summary><ul>'
            )

            for path in paths:
                write(
                    '<li class="path">'
                    + safe(path)
                    + '</li>'
                )

            write('</ul></details>')

        write('</details></section>')

    write(
        '<h2 id="images">Individual images</h2>'
        '<table><thead><tr>'
        '<th>Source</th><th>Format</th>'
        '<th>Health result</th><th>Coverage</th>'
        '<th>Findings</th>'
        '</tr></thead><tbody>'
    )

    for row in rows:
        counts = row.get("diagnostic_counts")

        if counts is None:
            counts = summarize_health_checks(row["checks"])

        write(
            '<tr><td class="path">'
            + safe(row["path"])
            + '</td><td>' + safe(row["format"])
            + '</td><td>' + safe(row["status"])
            + '</td><td>' + safe(row["coverage"])
            + '</td><td>'
            + safe(
                f'{counts["warnings"]} warnings, '
                f'{counts["advisories"]} advisories, '
                f'{counts["failed"]} errors'
            )
        )

        image_groups = group_health_findings(
            [row], include_coverage=False
        )

        if image_groups:
            write(
                '<details><summary>Interpreted findings'
                '</summary>'
            )

            for group in image_groups:
                write(
                    '<p><strong>'
                    + safe(group["title"])
                    + '</strong> · '
                    + safe(group["severity"])
                    + '</p>'
                )

                if group["explanation"]:
                    write(
                        '<p>'
                        + safe(group["explanation"])
                        + '</p>'
                    )

            write('</details>')

        write(
            '<details><summary>All inspection results'
            '</summary><table>'
            '<tr><th>Inspection</th><th>Result</th>'
            '<th>Original diagnostics</th></tr>'
        )

        for key, result in row["checks"].items():
            write(
                '<tr><td>'
                + safe(check_titles.get(key, key))
                + '</td><td>'
                + safe(result["status"])
                + '</td><td class="technical">'
                + safe(result.get("message", ""))
                + '</td></tr>'
            )

        write('</table></details></td></tr>')

    write('</tbody></table></main></body></html>')


def summarize_health_collection(records, *, group_by="directory"):
    """Aggregate existing observations without accessing source images."""
    from collections import Counter
    import os

    if group_by not in (
        "directory", "format", "make", "model",
        "software", "camera_software", "coverage",
    ):
        raise ValueError("Unsupported collection grouping")

    groups = {}

    for record in records:
        if group_by == "directory":
            raw_path = record["path"]
            name = os.path.dirname(raw_path) or "."

        elif group_by == "format":
            name = record.get("format") or tr("Unknown")

        elif group_by == "coverage":
            coverage = record.get("coverage")

            name = {
                "complete": tr("Complete"),
                "limited": tr("Limited"),
            }.get(coverage, tr("Unknown"))

        elif group_by == "software":
            name = " / ".join(
                record.get("software", ())
            ) or tr("Unknown")

        else:
            camera = record.get("camera", {})

            make = camera.get("make", "")
            model = camera.get("model", "")

            if group_by == "make":
                name = make or tr("Unknown")

            else:
                name = " ".join(
                    part for part in (make, model)
                    if part
                ) or tr("Unknown")

            if group_by == "camera_software":
                software = " / ".join(
                    record.get("software", ())
                ) or tr("Unknown")

                name = name + " | " + software

        if name not in groups:
            groups[name] = {
                "name": name,
                "images": 0,
                "paths": [],
                "warning_paths": [],
                "failed_paths": [],
                "limited_paths": [],
                "warnings": 0,
                "advisories": 0,
                "failed": 0,
                "limited": 0,
                "bytes": 0,
                "statuses": Counter(),
                "processing_seconds": 0.0,
                "processing_costs": Counter(),
            }
        group = groups[name]

        counts = record.get("diagnostic_counts")

        if counts is None:
            counts = summarize_health_checks(record["checks"])

        group["images"] += 1
        group["paths"].append(record["path"])

        if counts["warnings"]:
            group["warning_paths"].append(record["path"])

        if counts["failed"]:
            group["failed_paths"].append(record["path"])

        if record.get("coverage") == "limited":
            group["limited_paths"].append(record["path"])

        for key in ("warnings", "advisories", "failed"):
            group[key] += int(counts[key] > 0)

        group["limited"] += (
            record.get("coverage") == "limited"
        )

        size = record.get("bytes")

        if isinstance(size, int) and size >= 0:
            group["bytes"] += size

        group["statuses"][record["status"]] += 1

        group["processing_seconds"] += record.get(
            "processing_seconds", 0.0
        )

        group["processing_costs"].update(
            record.get("processing_costs", {})
        )

    for group in groups.values():
        count = group["images"]

        group["warning_rate"] = 100.0 * group["warnings"] / count
        group["failure_rate"] = 100.0 * group["failed"] / count
        group["limited_rate"] = 100.0 * group["limited"] / count
        group["average_processing_seconds"] = (
            group["processing_seconds"] / count
        )

        for key in (
            "paths", "warning_paths", "failed_paths", "limited_paths",
        ):
            group[key] = tuple(group[key])

    return sorted(
        groups.values(),
        key=lambda group: (
            -group["images"], group["name"].casefold()
        ),
    )


def compare_health_reports(previous, current):
    """Compare equivalent completed inspection inventories.

    This compares recorded observations, not file contents.
    """
    def inventory(report):
        if not isinstance(report, dict):
            raise ValueError("Invalid health report")

        if report.get("complete") is not True:
            raise ValueError(
                "Only completed inspection reports can be compared"
            )

        results = report.get("results")

        if not isinstance(results, list):
            raise ValueError("Report has no valid image inventory")

        rows = {}

        for record in results:
            if not isinstance(record, dict):
                raise ValueError("Invalid image record")

            path = record.get("path")
            checks = record.get("checks")

            if not isinstance(path, str) or not path:
                raise ValueError("Invalid report path")

            if path in rows:
                raise ValueError("Duplicate path in report")

            if not isinstance(checks, dict):
                raise ValueError("Missing inspection results")

            for key, result in checks.items():
                if (
                    not isinstance(key, str)
                    or not isinstance(result, dict)
                    or not isinstance(result.get("status"), str)
                    or not isinstance(result.get("message", ""), str)
                ):
                    raise ValueError("Invalid inspection observation")

            rows[path] = record

        return rows

    before = inventory(previous)
    after = inventory(current)

    if previous.get("inspection") != current.get("inspection"):
        raise ValueError(
            "The reports use different inspection modes"
        )

    def signatures(rows):
        combinations = {
            frozenset(row["checks"])
            for row in rows.values()
        }

        if len(combinations) > 1:
            raise ValueError(
                "The report contains inconsistent check selections"
            )

        return next(iter(combinations), frozenset())

    if before and after and signatures(before) != signatures(after):
        raise ValueError(
            "The reports use different check combinations"
        )

    def findings(record):
        return {
            (
                group["check"],
                group["severity"],
                group["category"],
            ): group["title"]
            for group in group_health_findings(
                [record], include_coverage=False
            )
        }

    changes = []

    for path in sorted(before.keys() | after.keys()):
        old = before.get(path)
        new = after.get(path)

        if old is None:
            changes.append({
                "path": path,
                "change": "Added to inspection",
                "details": "",
            })
            continue

        if new is None:
            changes.append({
                "path": path,
                "change": "Not in current inspection",
                "details": "",
            })
            continue

        old_findings = findings(old)
        new_findings = findings(new)

        added = new_findings.keys() - old_findings.keys()
        resolved = old_findings.keys() - new_findings.keys()

        for key in sorted(added):
            changes.append({
                "path": path,
                "change": "New finding",
                "details": new_findings[key],
            })

        for key in sorted(resolved):
            # A diagnostic disappearing because its validator
            # became unavailable is not evidence of resolution.
            result = new["checks"].get(key[0], {})
            status = result.get("status")

            if status in (
                "limited", "unchecked", "failure", "failed"
            ):
                change = "Finding no longer confirmed"
            else:
                change = "Finding no longer reported"

            changes.append({
                "path": path,
                "change": change,
                "details": old_findings[key],
            })

        for field in (
            "format", "dimensions", "bytes",
            "frames", "coverage",
        ):
            if old.get(field) != new.get(field):
                changes.append({
                    "path": path,
                    "change": "Observation changed",
                    "details": (
                        field + ": "
                        + str(old.get(field))
                        + " -> "
                        + str(new.get(field))
                    ),
                })

        for key in sorted(old["checks"]):
            a = old["checks"][key]["status"]
            b = new["checks"][key]["status"]

            if a != b:
                changes.append({
                    "path": path,
                    "change": "Check result changed",
                    "details": key + ": " + a + " -> " + b,
                })

    return {
        "previous": len(before),
        "current": len(after),
        "common": len(before.keys() & after.keys()),
        "changes": changes,
    }


def write_health_report(
    stream, suffix, rows, *,
    inspection, complete, inspected, total, check_titles,
):
    """Serialize an inspected collection into an already-open report."""
    import csv
    import json

    if suffix == ".json":
        json.dump(
            {
                "inspection": inspection,
                "complete": complete,
                "inspected": inspected,
                "total": total,
                "results": rows,
            },
            stream,
            ensure_ascii=False,
            indent=2,
        )

    elif suffix == ".csv":
        writer = csv.writer(stream)

        writer.writerow((
            "Path", "Format", "Status",
            "Dimensions", "Bytes", "Frames",
            "Coverage", "Check", "Result", "Findings",
        ))

        from kim_metadata_reader import spreadsheet_safe

        for row in rows:
            for key, result in row["checks"].items():
                writer.writerow([
                    spreadsheet_safe(value)
                    for value in (
                        row["path"],
                        row["format"],
                        row["status"],
                        row["dimensions"],
                        row["bytes"],
                        row["frames"],
                        row["coverage"],
                        check_titles.get(key, key),
                        result["status"],
                        result["message"],
                    )
                ])

    else:

        write_health_html_report(
            stream,
            rows,
            inspection=inspection,
            complete=complete,
            inspected=inspected,
            total=total,
            check_titles=check_titles,
        )
