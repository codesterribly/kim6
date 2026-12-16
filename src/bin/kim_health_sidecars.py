"""Protected XMP sidecar health inspection."""

import os
import re
import stat
import xml.etree.ElementTree as ET

from pathlib import Path
from threading import Lock

from kim_translation import tr
from kim_process import (
    ProcessCancelled,
    checkpoint,
    check_source,
    open_inspection_fd,
    source_token,
)


def result(status, message):
    return {
        "status": status,
        "message": str(message)[:4000],
    }


class SidecarInventory:
    """Inventory each selected directory once per inspection."""

    def __init__(self, image_suffixes):
        self.lock = Lock()
        self.directories = {}
        self.suffixes = {
            str(suffix).casefold().lstrip(".")
            for suffix in image_suffixes
        }

        self.suffixes.update({
            "cr2", "cr3", "nef", "arw", "dng",
            "raf", "orf", "rw2", "pef", "nrw",
        })

    def associated(self, path):
        path = Path(path)
        directory = path.parent

        with self.lock:
            if directory not in self.directories:
                sidecars = {}
                images = {}

                with os.scandir(directory) as entries:
                    for entry in entries:
                        checkpoint()

                        candidate = Path(entry.path)
                        stem = candidate.stem.casefold()
                        suffix = candidate.suffix.casefold()

                        if suffix == ".xmp":
                            sidecars.setdefault(
                                stem, []
                            ).append(candidate)

                        elif (
                            suffix.lstrip(".") in self.suffixes
                            and entry.is_file(
                                follow_symlinks=False
                            )
                        ):
                            images.setdefault(
                                stem, []
                            ).append(candidate)

                self.directories[directory] = (
                    sidecars, images
                )

            sidecars, images = self.directories[directory]
            stem = path.stem.casefold()

            return (
                tuple(sorted(sidecars.get(stem, ()))),
                tuple(sorted(images.get(stem, ()))),
            )


def inspect_sidecar(path, *, scalar_values=None):
    """Validate one bounded, protected UTF-8 XMP document."""

    checkpoint()

    info = path.lstat()

    if not stat.S_ISREG(info.st_mode):
        return result(
            "failure",
            tr("Not a regular sidecar file: ") + path.name,
        )

    if info.st_size > 8 * 1024**2:
        return result(
            "limited",
            tr("Sidecar exceeds the 8 MiB inspection limit: ")
            + path.name,
        )

    expected = source_token(info)
    fd = open_inspection_fd(path)

    try:
        if source_token(os.fstat(fd)) != expected:
            raise OSError("Sidecar changed before inspection")

        data = os.pread(fd, info.st_size + 1, 0)

        if (
            len(data) != info.st_size
            or source_token(os.fstat(fd)) != expected
        ):
            raise OSError("Sidecar changed during inspection")

    finally:
        os.close(fd)

    check_source(path, expected)
    checkpoint()

    try:
        text = data.decode("utf-8-sig")

    except UnicodeDecodeError:
        return result(
            "limited",
            tr("Unsupported sidecar encoding: ") + path.name,
        )

    if chr(0) in text or re.search(
        r"<!\s*(DOCTYPE|ENTITY)\b",
        text,
        re.IGNORECASE,
    ):
        return result(
            "limited",
            tr("Unsupported XML declarations: ") + path.name,
        )

    declaration = re.search(
        r"<\?xml[^>]*encoding\s*=\s*['\"]([^'\"]+)",
        text,
        re.IGNORECASE,
    )

    if (
        declaration
        and declaration.group(1).casefold()
            not in ("utf8", "utf-8")
    ):
        return result(
            "limited",
            tr("Unsupported declared encoding: ") + path.name,
        )

    try:
        document = ET.fromstring(text)

    except ET.ParseError as exc:
        check_source(path, expected)
        return result(
            "failed",
            path.name + ": " + str(exc),
        )

    check_source(path, expected)

    rdf = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF"

    if document.tag != rdf and document.find(".//" + rdf) is None:
        return result(
            "warning",
            path.name + ": "
            + tr("No RDF metadata container found."),
        )

    if scalar_values is not None:
        from kim_health_properties import (
            SCALAR_XMP_FIELDS,
            normalize_scalar_xmp,
        )

        rdf_description = (
            "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description"
        )

        observed = {}

        for description in document.iter(rdf_description):
            # Only direct, scalar RDF properties are supported.
            # Do not flatten structured or language-alternative values.
            for name in SCALAR_XMP_FIELDS.values():
                values = []

                if name in description.attrib:
                    values.append(description.attrib[name])

                for child in description.findall(name):
                    if len(child) == 0 and child.text is not None:
                        values.append(child.text)

                for value in values:
                    normalized = normalize_scalar_xmp(name, value)

                    if normalized is not None:
                        observed.setdefault(name, set()).add(normalized)

        scalar_values.update({
            name: next(iter(values))
            for name, values in observed.items()
            if len(values) == 1
        })

    return result(
        "passed",
        path.name + ": "
        + tr("XMP XML structure passed."),
    )


def inspect_sidecars(path, inventory, *, embedded=None):
    """Inspect sidecar integrity and conventional association."""

    path = Path(path)

    try:
        checkpoint()

        expected = source_token(path.lstat())

        sidecars, images = inventory.associated(path)

        if not sidecars:
            check_source(path, expected)

            return result(
                "absent",
                tr("No adjacent same-stem XMP sidecar found."),
            )

        findings = []

        if len(sidecars) > 1:
            findings.append(result(
                "warning",
                tr("Multiple same-stem XMP sidecars found."),
            ))

        if len(images) > 1:
            findings.append(result(
                "warning",
                tr("The sidecar stem matches multiple image files."),
            ))

        conflicts = []

        for sidecar in sidecars:
            checkpoint()

            observed = {}

            qualified = (
                embedded is not None
                and len(sidecars) == 1
                and len(images) == 1
            )

            inspected = inspect_sidecar(
                sidecar,
                scalar_values=observed if qualified else None,
            )

            findings.append(inspected)

            if qualified and inspected["status"] == "passed":
                for name in sorted(embedded.keys() & observed.keys()):
                    if embedded[name] != observed[name]:
                        tag = name.rsplit("}", 1)[-1]

                        conflicts.append({
                            "severity": "advisory",
                            "message": tr(
                                "Embedded XMP and sidecar differ for {tag}: "
                                "{sidecar}. Neither representation was modified."
                            ).format(
                                tag=tag,
                                sidecar=sidecar.name,
                            ),
                        })

        check_source(path, expected)

        severity = {
            "passed": 0,
            "limited": 1,
            "warning": 2,
            "failure": 3,
            "failed": 4,
        }

        status = max(
            (item["status"] for item in findings),
            key=severity.__getitem__,
        )

        if conflicts and status == "passed":
            status = "advisory"

        combined = result(
            status,
            " ".join(
                item["message"] for item in findings
            ),
        )

        if conflicts:
            combined["message"] += " " + " ".join(
                item["message"] for item in conflicts
            )

            combined["findings"] = [
                {
                    "severity": item["status"],
                    "message": item["message"],
                }
                for item in findings
                if item["status"] in (
                    "warning", "failure", "failed", "limited"
                )
            ] + conflicts

        return combined

    except ProcessCancelled:
        raise

    except (OSError, ValueError, RuntimeError) as exc:
        return result("failure", exc)
