"""Read-only privacy observations."""

from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path

from kim_process import (
    ProcessCancelled,
    check_source,
    checkpoint,
    open_inspection_fd,
    run_bounded_process,
    run_process,
    source_token,
)

LAYERED_FORMATS = frozenset({"PSD", "PSB", "XCF"})

_LOCATION_DESC_KEYS = frozenset({
    "city", "sub-location", "sublocation", "state", "province-state",
    "country", "country-primarylocationname", "countrycode",
    "locationshown", "locationshowncity", "locationshownsublocation",
    "locationshownprovincestate", "locationshowncountryname",
    "locationcreated", "locationcreatedcity", "locationcreatedsublocation",
    "locationcreatedprovincestate", "locationcreatedcountryname",
    "location",
})

_SERIAL_KEYS = frozenset({
    "serialnumber", "internalserialnumber", "lensserialnumber",
    "bodyserialnumber", "cameraserialnumber", "imageuniqueid",
})

_DESCRIPTIVE_KEYS = frozenset({
    "artist", "creator", "by-line", "author", "ownername",
    "cameraownername", "copyright", "copyrightnotice", "rights",
    "credit", "source", "contact", "caption-abstract", "description",
    "imagedescription", "usercomment", "title", "objectname",
    "subject", "keywords", "xpauthor", "xpcomment", "xpkeywords",
    "xpsubject", "xptitle",
})

_PREVIEW_KEYS = frozenset({
    "thumbnailimage", "previewimage", "jpgfromraw", "otherimage",
    "mpimage", "mpimage1", "mpimage2", "mpimage3", "mpimage4",
    "photoshopthumbnail",
})

def _classify_metadata_tags(tags: dict) -> dict:
    """Categorize present metadata tag names WITHOUT returning their values."""
    categories: dict[str, list[str]] = {
        "gps": [],
        "location_descriptions": [],
        "serial_numbers": [],
        "descriptive_fields": [],
        "embedded_previews": [],
    }
    for raw_key in sorted(tags):
        if raw_key == "SourceFile":
            continue
        group_parts = raw_key.split(":")
        leaf = group_parts[-1].lower()
        group_l = group_parts[0].lower() if len(group_parts) > 1 else ""
        if group_l == "gps" or leaf.startswith("gps"):
            categories["gps"].append(raw_key)
        elif leaf in _LOCATION_DESC_KEYS:
            categories["location_descriptions"].append(raw_key)
        elif leaf in _SERIAL_KEYS:
            categories["serial_numbers"].append(raw_key)
        elif leaf in _DESCRIPTIVE_KEYS:
            categories["descriptive_fields"].append(raw_key)
        elif leaf in _PREVIEW_KEYS or leaf.startswith("mpimage"):
            categories["embedded_previews"].append(raw_key)
    return {
        name: {"present": bool(keys), "count": len(keys), "tags": keys}
        for name, keys in categories.items()
    }


def _read_metadata_tag_names(path: Path, expected_token: tuple) -> tuple[dict, str | None]:
    """Read metadata via O_NOATIME stdin fd; returns ({tag: None}, error)."""
    if shutil.which("exiftool") is None:
        return {}, "exiftool is unavailable."

    check_source(path, expected_token)
    fd = open_inspection_fd(path)
    try:
        if source_token(os.fstat(fd)) != expected_token:
            raise ValueError("Source changed before metadata inspection.")
        result = run_bounded_process(
            [
                "exiftool", "-json", "-a", "-G1", "-struct",
                "-GPS:all",
                "-EXIF:all",
                "-IPTC:all",
                "-XMP:all",
                "-MPF:all",
                "-ThumbnailImage",
                "-PreviewImage",
                "-JpgFromRaw",
                "-OtherImage",
                "--", "-",
            ],
            stdin=fd,
            limit=4 * 1024 * 1024,
            timeout=30,
        )
        if source_token(os.fstat(fd)) != expected_token:
            raise ValueError("Source changed during metadata inspection.")
    finally:
        os.close(fd)

    check_source(path, expected_token)
    if result.returncode != 0:
        return {}, (
            result.stderr.decode("utf-8", "replace").strip()[:300]
            or "ExifTool failed to inspect metadata."
        )
    try:
        rows = json.loads(result.stdout.decode("utf-8", "replace"))
    except ValueError as exc:
        return {}, f"Malformed ExifTool output: {exc}"
    if not rows or not isinstance(rows[0], dict):
        return {}, "ExifTool returned no metadata records."
    # Strip all values immediately so sensitive data never leaves this helper.
    return {k: None for k in rows[0] if k != "SourceFile"}, None


def _inspect_auxiliary(path: Path, fmt_name: str) -> dict:
    aux = {
        "gain_map": False,
        "mpf": False,
        "dependent_thumbnail_mpf": False,
        "motion_photo": False,
        "camera_mpf": None,
        "inspected": fmt_name == "JPEG",
    }
    if fmt_name != "JPEG":
        return aux

    from kim_jpeg_gainmap import (
        GainMapError,
        inspect_container,
        inspect_dependent_thumbnail_mpf,
        protected_read,
    )

    try:
        raw = protected_read(str(path))
    except (OSError, ValueError, GainMapError):
        aux["inspected"] = False
        return aux

    try:
        layout = inspect_container(raw)
        if layout is not None:
            aux["mpf"] = True
            items = getattr(layout, "items", None) or ()
            if any("gain" in str(getattr(i, "semantic", "")).lower() for i in items):
                aux["gain_map"] = True
            if any("motion" in str(getattr(i, "semantic", "")).lower() for i in items):
                aux["motion_photo"] = True
    except (GainMapError, ValueError, OSError, TypeError):
        pass

    try:
        dep = inspect_dependent_thumbnail_mpf(raw)
        if isinstance(dep, dict):
            aux["mpf"] = True
            aux["dependent_thumbnail_mpf"] = True
            aux["camera_mpf"] = dep.get("camera")
    except (GainMapError, ValueError, OSError, TypeError):
        pass

    return aux


def inspect_privacy(raw_path: str | Path) -> dict:
    """Phase A: Read-only privacy inspection without disclosing sensitive values."""
    checkpoint()
    path = Path(raw_path)
    report: dict = {
        "path": str(raw_path),
        "status": "failed",
        "format": None,
        "width": None,
        "height": None,
        "frames": None,
        "orientation": None,
        "categories": None,
        "auxiliary": None,
        "uninspectable_reason": None,
        "automatic_privacy_guarantee": False,
        "privacy_redacted": True,
    }

    if not path.exists() and not path.is_symlink():
        report["status"] = "absent"
        report["uninspectable_reason"] = "File does not exist."
        return report

    try:
        st = path.lstat()
    except OSError as exc:
        report["status"] = "failed"
        report["uninspectable_reason"] = str(exc)
        return report

    if stat.S_ISLNK(st.st_mode):
        report["status"] = "unsupported"
        report["uninspectable_reason"] = "Symlink inputs are not supported."
        return report

    if not stat.S_ISREG(st.st_mode):
        report["status"] = "unsupported"
        report["uninspectable_reason"] = "Only regular files can be inspected."
        return report

    if shutil.which("magick") is None:
        report["status"] = "unavailable"
        report["uninspectable_reason"] = "ImageMagick is unavailable."
        return report

    token = source_token(st)
    try:
        from kim_image_encoding import inspect_image_source

        res = inspect_image_source(
            path,
            token,
            fields="%m|%w|%h|%n|%[orientation]\n",
            timeout=30,
        )
        checkpoint()
        if res.returncode != 0:
            report["status"] = "failed"
            report["uninspectable_reason"] = (
                res.stderr.decode("utf-8", "replace").strip()[:300]
                or "Image header could not be inspected."
            )
            return report

        lines = [
            ln.strip()
            for ln in res.stdout.decode("utf-8", "replace").splitlines()
            if ln.strip()
        ]
        if not lines:
            report["status"] = "failed"
            report["uninspectable_reason"] = "Image inspection returned no records."
            return report

        parts = lines[0].split("|")
        if len(parts) < 5:
            report["status"] = "failed"
            report["uninspectable_reason"] = "Unexpected image inspection record."
            return report

        fmt_name = parts[0].upper()
        width, height, frames = int(parts[1]), int(parts[2]), int(parts[3])
        orientation = parts[4]
        # Match displayed geometry produced by -auto-orient during redaction.
        if orientation in ("LeftTop", "RightTop", "RightBottom", "LeftBottom"):
            width, height = height, width
        report.update({
            "format": fmt_name,
            "width": width,
            "height": height,
            "frames": frames,
            "orientation": orientation,
        })

        tag_names, meta_err = _read_metadata_tag_names(path, token)
        if meta_err is not None:
            report["status"] = "partial"
            report["uninspectable_reason"] = meta_err
        else:
            report["status"] = "ok"
        report["categories"] = _classify_metadata_tags(tag_names)
        report["auxiliary"] = _inspect_auxiliary(path, fmt_name)

        check_source(path, token)
        return report
    except ProcessCancelled:
        raise
    except Exception as exc:
        report["status"] = "failed"
        report["uninspectable_reason"] = str(exc)
        return report
