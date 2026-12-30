"""Headless CLI-05..CLI-10 reporting for KIMng (version, actions, explain, doctor, config, capabilities).

Zero Qt imports. Reuses existing manifest, diagnostics, settings, and
capability infrastructure without duplicating registries or mutating state.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from kim_diagnostics import (
    dependency_results,
    inspect_manifest_files,
    read_manifest,
)
from kim_settings_file import (
    PROCESSING_DEFAULTS,
    SETTINGS_SCHEMA_KEY,
    SETTINGS_SCHEMA_VERSION,
    config_path,
    default_settings,
    output_policy_from_values,
    read_settings,
    settings_schema,
    validated_setting,
)


SCHEMA_VERSION = 1

_SENSITIVE_KEY_PATTERN = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|API_KEY|PRIVATE_KEY|AUTH)",
    re.IGNORECASE,
)

# Authoritative action inventory matching src/bin/kim_all routing.
# Fields: (id, category, summary, usage, entry_point, mode, dependencies,
#          review_required, preserves_source, eligibility, doc_ref)
_ACTION_SPECS: tuple[tuple, ...] = (
    ("about", "utility", "Show About KIMng information.", "kim_all about", "kdialog", "read-only", ("kdialog",), False, True, "Graphical desktop dialog.", "docs/index.html"),
    ("actions", "diagnostic", "List active public dispatcher actions and invocation contracts.", "kim_all [--json] actions", "kim_cli.py", "read-only", (), False, True, "Always available without Qt or media tools.", "docs/ACTIONS.md"),
    ("album", "create", "Build a validated multi-page PDF album from selected images.", "kim_all album -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; creates a separate PDF.", "docs/ACTIONS.md"),
    ("animate", "create", "Create an ordered animated GIF or APNG from selected images.", "kim_all animate [--format gif|apng] [--delay CS] [--loop N] [--canvas-mode fit|fill|preserve] [--output PATH] -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; creates a separate animation.", "docs/ACTIONS.md"),
    ("capabilities", "diagnostic", "Report detected ImageMagick and FFmpeg backend capabilities.", "kim_all [--json] capabilities", "kim_cli.py", "read-only", (), False, True, "Reports backend availability; never guarantees operation safety.", "docs/FORMATS.md"),
    ("capturedate", "metadata", "Inspect or update embedded photo capture date and file modification date.", "kim_all capturedate --interactive|<options> -- <photos...>", "kim_date_dialog.py", "review-required", ("exiftool",), True, True, "Qualified image containers with established timezone rules.", "docs/ACTIONS.md"),
    ("checkextensions", "inspect", "Inspect image content and extensions without modifying originals.", "kim_all checkextensions [--directory DIR] -- [files or dirs...]", "kim_extensions_dialog.py", "read-only", ("magick",), False, True, "Files or nonrecursive directories.", "docs/ACTIONS.md"),
    ("collage", "create", "Create a grid, mosaic, hero, filmstrip, or scattered image collage.", "kim_all collage [--layout NAME] [options] -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; creates a separate image.", "docs/ACTIONS.md"),
    ("config", "diagnostic", "Show effective read-only configuration and key provenance.", "kim_all [--json] config [show]", "kim_cli.py", "read-only", (), False, True, "Always available without Qt; redacts sensitive keys.", "docs/ACTIONS.md"),
    ("contactsheet", "create", "Create a reviewed image contact sheet.", "kim_all contactsheet -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; creates a separate output.", "docs/ACTIONS.md"),
    ("copyright", "metadata", "Update creator, copyright notice, and usage-rights fields.", "kim_all copyright [--creator TEXT] [--notice TEXT] [--usage-rights TEXT] [--year YYYY] -- <files...>", "kim_metadata_workflow.py", "review-required", ("exiftool",), True, True, "Qualified image containers; preserves pixels and ICC.", "docs/ACTIONS.md"),
    ("crop", "edit", "Open the reviewed image cropping workflow.", "kim_all crop -- <files...>", "kim_image_ops_dialog.py", "create-only", ("magick",), True, True, "Ordinary raster images; layered documents rejected.", "docs/ACTIONS.md"),
    ("datesync", "metadata", "Synchronize DateTimeOriginal and filesystem modification time.", "kim_all datesync --direction exif-to-file|file-to-exif|--interactive -- <files...>", "kim_date_dialog.py", "review-required", ("exiftool",), True, True, "Requires an established camera timezone.", "docs/ACTIONS.md"),
    ("doctor", "diagnostic", "Run installed runtime integrity, dependency, and menu diagnostics.", "kim_all [--json] doctor", "kim_cli.py", "read-only", (), False, True, "Runs from installed prefix without requiring source checkout.", "INSTALL.md"),
    ("gallery", "create", "Open the classic HTML image gallery creator.", "kim_all gallery -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; writes to a separate directory.", "docs/ACTIONS.md"),
    ("gallery-choose", "create", "Choose between classic Image gallery and Photo story.", "kim_all gallery-choose -- <files...>", "kim_gallery_chooser.py", "create-only", ("magick",), True, True, "Supported still images.", "docs/ACTIONS.md"),
    ("help", "diagnostic", "Display the command reference.", "kim_all help", "kim_all", "read-only", (), False, True, "Always available.", "docs/ACTIONS.md"),
    ("icons", "create", "Generate a reviewed icon set from one still image or SVG.", "kim_all icons [-- <image>]", "kim_icon_dialog.py", "create-only", ("magick",), True, True, "Single still image or SVG.", "docs/ACTIONS.md"),
    ("inspect", "inspect", "Inspect media files read-only using a privacy-safe technical inventory.", "kim_all [--json] inspect -- <files...>", "kim_cli.py", "read-only", (), False, True, "Images, videos, and arbitrary paths; reports absent/unsupported/failed.", "docs/ACTIONS.md"),
    ("inspectintegrity", "inspect", "Open Check Image Health with integrity checks enabled.", "kim_all inspectintegrity -- <files...>", "kim_extensions_dialog.py", "read-only", ("magick",), False, True, "Selected image files.", "docs/ACTIONS.md"),
    ("license", "utility", "Open the installed KIMng license.", "kim_all license", "xdg-open", "read-only", ("xdg-open",), False, True, "Desktop environment with xdg-open.", "LICENSE.md"),
    ("live-photo", "create", "Review and create copies of a verified JPEG or HEIC and MOV Live Photo pair.", "kim_all live-photo -- <still> <movie>", "kim_live_photo_dialog.py", "create-only", ("exiftool", "ffprobe"), True, True, "Exactly one verified still image and one matching MOV pair; creates separate copies.", "docs/ACTIONS.md"),
    ("location-apply", "metadata", "Apply GPS coordinates using Review Changes.", "kim_all location-apply -- <images...>", "kim_location_dialog.py", "review-required", ("exiftool",), True, True, "Qualified image containers.", "docs/ACTIONS.md"),
    ("location-copy", "metadata", "Copy GPS coordinates from a reference image.", "kim_all location-copy -- <images...>", "kim_location_dialog.py", "review-required", ("exiftool",), True, True, "Qualified image containers.", "docs/ACTIONS.md"),
    ("location-gpx", "metadata", "Geotag images from a GPX track.", "kim_all location-gpx -- <images...>", "kim_location_dialog.py", "review-required", ("exiftool",), True, True, "Qualified image containers and GPX file.", "docs/ACTIONS.md"),
    ("location-reduce", "metadata", "Reduce GPS coordinate precision in images.", "kim_all location-reduce -- <images...>", "kim_location_dialog.py", "review-required", ("exiftool",), True, True, "Qualified image containers.", "docs/ACTIONS.md"),
    ("location-report", "inspect", "Inspect embedded image GPS location data (read-only).", "kim_all location-report -- <images...>", "kim_location_dialog.py", "read-only", ("exiftool",), False, True, "Read-only metadata inspection.", "docs/ACTIONS.md"),
    ("manual", "utility", "Open the installed KIMng User Guide.", "kim_all manual", "kim_manual_viewer.py", "read-only", (), False, True, "Uses xdg-open or internal viewer.", "docs/index.html"),
    ("metadata-compare", "inspect", "Compare metadata of two images side by side (read-only).", "kim_all metadata-compare -- <image1> <image2>", "kim_metadata_launch.py", "read-only", ("exiftool",), False, True, "Two selected images.", "docs/ACTIONS.md"),
    ("metadata-edit", "metadata", "Open the Metadata Editor change planner.", "kim_all metadata-edit -- <files...>", "kim_metadata_launch.py", "review-required", ("exiftool",), True, True, "Qualified descriptive metadata containers.", "docs/ACTIONS.md"),
    ("metadata-view", "inspect", "Open the read-only Metadata Browser.", "kim_all metadata-view -- <files...>", "kim_metadata_launch.py", "read-only", ("exiftool",), False, True, "Selected images.", "docs/ACTIONS.md"),
    ("overlay", "edit", "Open the reviewed image overlay workflow.", "kim_all overlay -- <files...>", "kim_image_ops_dialog.py", "create-only", ("magick",), True, True, "Ordinary raster images; layered documents rejected.", "docs/ACTIONS.md"),
    ("pdf-extract", "create", "Extract embedded images from selected PDFs.", "kim_all pdf-extract -- <files...>", "kim_pdf_extract.py", "create-only", ("magick",), True, True, "Selected PDF files.", "docs/ACTIONS.md"),
    ("pdf-pages", "create", "Convert selected PDF pages into separate image outputs.", "kim_all pdf-pages -- <files...>", "kim_pdf_pages.py", "create-only", ("magick",), True, True, "Selected PDF files.", "docs/ACTIONS.md"),
    ("photo-story", "create", "Open the Photo story editor for multi-page HTML or ZIP publication.", "kim_all photo-story -- <files...>", "kim_photo_story_dialog.py", "create-only", ("magick",), True, True, "Supported still images; creates separate destination.", "docs/ACTIONS.md"),
    ("plan", "diagnostic", "Generate a read-only, non-authorizing execution plan preview.", "kim_all [--json] plan <resize|rotate|convert|compress> [options] -- <files...>", "kim_cli.py", "read-only", ("magick",), False, True, "Creates no derivatives and modifies no originals.", "docs/ACTIONS.md"),
    ("print", "create", "Create a validated multi-page print PDF.", "kim_all print -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; creates a separate PDF.", "docs/ACTIONS.md"),
    ("rename", "metadata", "Review exact proposed filenames before saving or renaming.", "kim_all rename <mode> [--output-dir DIR] -- <files...>", "kim_rename.py", "review-required", (), True, True, "Selected files; original rename requires confirmation.", "docs/ACTIONS.md"),
    ("settings", "utility", "Open KIMng Settings.", "kim_all settings", "kim_settings_dialog.py", "utility", (), False, True, "Graphical desktop session.", "docs/index.html"),
    ("slideshow", "create", "Build an H.264/yuv420p MP4 slideshow from still images.", "kim_all slideshow [options] -- <photos...>", "kim_composition.py", "create-only", ("magick", "ffmpeg"), True, True, "Up to 200 non-RAW, non-layered, non-HDR, non-animated images.", "docs/ACTIONS.md"),
    ("stripmeta", "metadata", "Remove all, GPS, or recognized AI-generation metadata.", "kim_all stripmeta [--mode all|gps|ai] [--remove-ai] -- <files...>", "kim_metadata_workflow.py", "review-required", ("exiftool",), True, True, "Qualified image containers; selective modes preserve pixels and ICC.", "docs/ACTIONS.md"),
    ("tiffjoin", "create", "Join selected image frames in order into a multi-page TIFF.", "kim_all tiffjoin [--output PATH] -- <files...>", "kim_composition.py", "create-only", ("magick",), True, True, "Supported still images; creates a separate TIFF.", "docs/ACTIONS.md"),
    ("timeshift", "metadata", "Shift local camera timestamps by a fixed offset.", "kim_all timeshift --offset [+|-]HH:MM:SS [--fields all|capture] -- <files...>", "kim_date_dialog.py", "review-required", ("exiftool",), True, True, "Qualified image containers; preserves subseconds and TZ tags.", "docs/ACTIONS.md"),
    ("trace", "diagnostic", "Enable private execution diagnostics for a dispatcher action.", "kim_all trace ACTION [arguments...]", "kim_all", "diagnostic", (), False, True, "Wraps one non-trace dispatcher action.", "docs/DEVELOPMENT.md"),
    ("version", "diagnostic", "Report installed version, revision, build fingerprint, and runtime identity.", "kim_all [--json] --version", "kim_cli.py", "read-only", (), False, True, "Always available without Qt or media tools.", "docs/ACTIONS.md"),
    ("video", "video", "Transcode videos to H.264, H.265, or AV1 derivatives with FFmpeg.", "kim_all video [options] -- <files...>", "kim_video_convert.py", "create-only", ("ffmpeg", "ffprobe"), True, True, "Creates separate video derivatives; originals preserved.", "docs/ACTIONS.md"),
    ("videoaudio", "video", "Extract the first audio stream or remux a silent video copy.", "kim_all videoaudio --mode extract|mute [options] -- <videos...>", "kim_video_audio.py", "create-only", ("ffmpeg", "ffprobe"), True, True, "Creates separate derived files; originals preserved.", "docs/ACTIONS.md"),
    ("videoframes", "video", "Extract a single frame, midpoint thumbnail, or contact sheet from video.", "kim_all videoframes --mode single|thumbnail|contact [options] -- <videos...>", "kim_video_frames.py", "create-only", ("ffmpeg", "ffprobe"), True, True, "Creates separate derived images; originals preserved.", "docs/ACTIONS.md"),
    ("videogif", "video", "Create a palette-optimized animated GIF from video.", "kim_all videogif [options] -- <videos...>", "kim_video_gif.py", "create-only", ("ffmpeg", "ffprobe"), True, True, "Max 15s / 360 frames; originals preserved.", "docs/ACTIONS.md"),
)

# Authoritative schema metadata for CLI-09 config reporting.
# Built lazily so lightweight CLI commands (--version, actions, doctor) do not
# import kim_destination / kim_metadata_profiles at module load time.
_PROCESSING_TYPES: dict[str, str] = {
    "KIM_PROCESSING_JPEG_SCAN": "enum",
    "KIM_PROCESSING_JPEG_OPTIMIZE": "bool",
    "KIM_PROCESSING_JP2_MODE": "enum",
    "KIM_PROCESSING_JP2_QUALITY": "int",
    "KIM_PROCESSING_RESIZE_FILTER": "enum",
    "KIM_PROCESSING_BACKGROUND": "color",
}


def _config_schema() -> tuple[dict[str, str], dict[str, tuple[str, str, str]]]:
    runtime_defaults = default_settings()
    schema: dict[str, tuple[str, str, str]] = {
        "KIM_POLICY": (runtime_defaults["KIM_POLICY"], "enum", "Default output policy: create or overwrite."),
        "KIM_POLICY_LOCKED": (runtime_defaults["KIM_POLICY_LOCKED"], "bool", "Prevent output policy overrides."),
        "KIM_DESTINATION_MODE": (runtime_defaults["KIM_DESTINATION_MODE"], "enum", "Default derivative destination mode ('source' or 'preferred')."),
        "KIM_DESTINATION_FOLDER": (runtime_defaults["KIM_DESTINATION_FOLDER"], "path", "Preferred default output directory when mode is 'preferred'."),
        "KIM_DESTINATION_SUBFOLDER_MODE": (runtime_defaults["KIM_DESTINATION_SUBFOLDER_MODE"], "enum", "Optional output subfolder mode."),
        "KIM_DESTINATION_SUBFOLDER_NAME": (runtime_defaults["KIM_DESTINATION_SUBFOLDER_NAME"], "string", "Optional output subfolder name."),
        "KIM_FILENAME_COLLISION_POLICY": (runtime_defaults["KIM_FILENAME_COLLISION_POLICY"], "enum", "Collision handling policy ('number', 'skip', or 'block')."),
        "KIM_NAME_AFFIX_POSITION": (runtime_defaults["KIM_NAME_AFFIX_POSITION"], "enum", "Derivative filename affix position ('prefix' or 'suffix')."),
        "KIM_COPYRIGHT_CREATOR": ("", "string", "Default creator/artist for copyright action."),
        "KIM_COPYRIGHT_NOTICE": ("", "string", "Default copyright notice template (supports {YEAR})."),
        "KIM_COPYRIGHT_USAGE_RIGHTS": ("", "string", "Default usage-rights statement."),
        "KIM_LOCATION_UNITS": (runtime_defaults["KIM_LOCATION_UNITS"], "enum", "Display units for location tools."),
        "KIM_LOCATION_ONLINE_MAPS": (runtime_defaults["KIM_LOCATION_ONLINE_MAPS"], "bool", "Whether online map tile fetching is enabled."),
        "KIM_COMPLETION_NOTIFY": (runtime_defaults["KIM_COMPLETION_NOTIFY"], "enum", "Show desktop notification on batch completion ('always', 'inactive', or 'never')."),
        "KIM_COMPLETION_OPEN_OUTPUT": (runtime_defaults["KIM_COMPLETION_OPEN_OUTPUT"], "bool", "Open output location after batch completion."),
        "KIM_COMPLETION_SOUND": (runtime_defaults["KIM_COMPLETION_SOUND"], "bool", "Play completion sound."),
        "KIM_WEB_COLOR_MODE": ("srgb", "enum", "Color mode for Web Export."),
        "KIM_WEB_QUALITY_JPEG": (runtime_defaults["KIM_WEB_QUALITY_JPEG"], "int", "Web Export JPEG quality preset (1-100)."),
        "KIM_WEB_QUALITY_WEBP": (runtime_defaults["KIM_WEB_QUALITY_WEBP"], "int", "Web Export WebP quality preset (1-100)."),
        "KIM_WEB_QUALITY_AVIF": (runtime_defaults["KIM_WEB_QUALITY_AVIF"], "int", "Web Export AVIF quality preset (1-100)."),
        SETTINGS_SCHEMA_KEY: (SETTINGS_SCHEMA_VERSION, "int", "Persisted Settings schema version."),
    }
    for key, value in PROCESSING_DEFAULTS.items():
        schema.setdefault(key, (value, _PROCESSING_TYPES.get(key, "string"), "Shared processing preference."))
    return runtime_defaults, schema


def _runtime_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _settings_path() -> Path:
    return config_path()


def _is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY_PATTERN.search(key))


def _action_dict(spec: tuple) -> dict:
    (
        action_id,
        category,
        summary,
        usage,
        entry_point,
        mode,
        deps,
        review_required,
        preserves_source,
        eligibility,
        doc_ref,
    ) = spec
    return {
        "id": action_id,
        "category": category,
        "summary": summary,
        "usage": usage,
        "entry_point": entry_point,
        "mode": mode,
        "dependencies": list(deps),
        "review_required": review_required,
        "preserves_source": preserves_source,
        "eligibility": eligibility,
        "doc_ref": doc_ref,
    }


def build_version_report() -> tuple[dict, int]:
    runtime = _runtime_root()
    manifest_error = None
    manifest = None
    try:
        manifest = read_manifest(runtime)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        manifest_error = str(exc)

    if manifest is not None:
        install_mode = "installed"
        build_state = "manifest-present"
    elif manifest_error is not None:
        install_mode = "unverified"
        build_state = "manifest-invalid"
    else:
        install_mode = "source"
        build_state = "source-checkout"

    payload = {
        "schema_version": SCHEMA_VERSION,
        "command": "version",
        "status": "error" if manifest_error else "ok",
        "product": "KIMng",
        "version": manifest.get("version") if manifest else None,
        "revision": manifest.get("revision") if manifest else None,
        "build_sha256": manifest.get("build_sha256") if manifest else None,
        "manifest_schema": manifest.get("schema") if manifest else None,
        "install_mode": install_mode,
        "build_state": build_state,
        "runtime_dir": str(runtime),
        "python_version": sys.version.split()[0],
    }
    if manifest_error:
        payload["error"] = manifest_error
    return payload, (1 if manifest_error else 0)


def build_actions_report() -> tuple[dict, int]:
    actions = [_action_dict(spec) for spec in sorted(_ACTION_SPECS, key=lambda s: s[0])]
    return {
        "schema_version": SCHEMA_VERSION,
        "command": "actions",
        "status": "ok",
        "count": len(actions),
        "actions": actions,
    }, 0


def build_doctor_report() -> tuple[dict, int]:
    runtime = _runtime_root()
    version_data, version_rc = build_version_report()

    manifest = None
    manifest_error = None
    try:
        manifest = read_manifest(runtime)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        manifest_error = str(exc)

    integrity_counts = {"verified": 0, "changed": 0, "missing": 0, "unsafe": 0}
    integrity_issues = []
    if manifest is not None:
        for name, state, detail, _ in inspect_manifest_files(runtime, manifest):
            integrity_counts[state] = integrity_counts.get(state, 0) + 1
            if state != "verified":
                integrity_issues.append({"file": name, "status": state, "detail": detail})

    dep_script = Path(__file__).resolve().parent / "kim_dependencies.sh"
    dep_rows = dependency_results(dep_script) if dep_script.is_file() else None
    dependencies = [
        {"tier": r[0], "name": r[1], "purpose": r[2], "detail": r[3], "status": r[4]}
        for r in (dep_rows or ())
    ]
    missing_required = [
        d["name"] for d in dependencies if d["tier"] == "required" and d["status"] != "Available"
    ]

    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    menu_dirs = [xdg_data / "kio" / "servicemenus", Path("/usr/share/kio/servicemenus")]
    service_menus = []
    for menu_dir in menu_dirs:
        if menu_dir.is_dir():
            files = sorted(p.name for p in menu_dir.glob("kim*.desktop"))
            if files:
                service_menus.append({"directory": str(menu_dir), "count": len(files), "files": files})

    install_candidates = []
    which_kim = shutil.which("kim_all")
    if which_kim:
        install_candidates.append(str(Path(which_kim).resolve()))
    for base in (xdg_data / "kimng", Path("/usr/share/kimng")):
        candidate = base / "bin" / "kim_all"
        if candidate.is_file():
            resolved = str(candidate.resolve())
            if resolved not in install_candidates:
                install_candidates.append(resolved)

    has_issues = bool(
        manifest_error
        or integrity_issues
        or missing_required
        or version_rc != 0
    )
    status = "degraded" if has_issues else "ok"

    return {
        "schema_version": SCHEMA_VERSION,
        "command": "doctor",
        "status": status,
        "build": {
            "install_mode": version_data["install_mode"],
            "build_state": version_data["build_state"],
            "revision": version_data["revision"],
            "build_sha256": version_data["build_sha256"],
            "runtime_dir": str(runtime),
            "manifest_error": manifest_error,
        },
        "runtime_integrity": {
            "checked": manifest is not None,
            "counts": integrity_counts,
            "issues": integrity_issues,
        },
        "dependencies": dependencies,
        "missing_required_dependencies": missing_required,
        "service_menus": service_menus,
        "duplicate_installations": install_candidates if len(install_candidates) > 1 else [],
        "installations": install_candidates,
    }, (1 if has_issues else 0)


def _read_persisted_settings() -> tuple[dict[str, str], str | None]:
    path = _settings_path()
    try:
        entries = read_settings(path)
        settings_schema(entries)
        return dict(entries), None
    except (OSError, UnicodeError, ValueError) as exc:
        return {}, str(exc)


def _effective_config_entry(
    key: str,
    persisted: dict[str, str],
    runtime_defaults: dict[str, str] | None = None,
    schema: dict[str, tuple[str, str, str]] | None = None,
) -> dict:
    if runtime_defaults is None or schema is None:
        runtime_defaults, schema = _config_schema()
    default, kind, description = schema[key]
    in_settings = key in persisted
    in_env = key in os.environ
    sensitive = _is_sensitive_key(key)

    if in_env:
        source = "environment"
        raw_value = os.environ[key]
    elif in_settings:
        source = "settings"
        raw_value = persisted[key]
    else:
        source = "default"
        raw_value = default

    if key == "KIM_POLICY":
        policy, locked = output_policy_from_values(persisted)
        if locked:
            source = "settings" if in_settings else "default"
            raw_value = persisted.get(key, default)
        valid = validated_setting(key, raw_value) is not None
        effective_value = policy
    elif key == "KIM_POLICY_LOCKED":
        source = "settings" if in_settings else "default"
        raw_value = persisted.get(key, default)
        valid = validated_setting(key, raw_value) is not None
        _, locked = output_policy_from_values(persisted)
        effective_value = "yes" if locked else "no"
    elif key == SETTINGS_SCHEMA_KEY:
        valid = raw_value == SETTINGS_SCHEMA_VERSION
        effective_value = raw_value
    elif key in runtime_defaults:
        normalized = validated_setting(key, raw_value)
        valid = normalized is not None
        effective_value = normalized if normalized is not None else raw_value
    else:
        valid = True
        if kind == "bool" and raw_value not in ("", "yes", "no"):
            valid = False
        elif kind == "int" and raw_value != "":
            try:
                int(raw_value)
            except ValueError:
                valid = False
        effective_value = raw_value

    display_value = "<redacted>" if (sensitive and effective_value) else effective_value
    return {
        "key": key,
        "value": display_value,
        "source": source,
        "type": kind,
        "valid": valid,
        "sensitive": sensitive,
        "persisted_present": in_settings,
        "env_present": in_env,
        "default": "<redacted>" if (sensitive and default) else default,
        "description": description,
    }


def build_config_report(args: list[str]) -> tuple[dict, int]:
    persisted, read_error = _read_persisted_settings()
    sub = args[0] if args else "show"

    if sub == "show":
        runtime_defaults, schema = _config_schema()
        entries = [
            _effective_config_entry(key, persisted, runtime_defaults, schema)
            for key in sorted(schema)
        ]
        payload = {
            "schema_version": SCHEMA_VERSION,
            "command": "config",
            "subcommand": "show",
            "status": "error" if read_error else "ok",
            "settings_path": str(_settings_path()),
            "entries": entries,
        }
        if read_error:
            payload["error"] = read_error
        return payload, (1 if read_error else 0)

    return {
        "schema_version": SCHEMA_VERSION,
        "command": "config",
        "status": "unsupported",
        "error": f"Unknown config subcommand: {sub}",
    }, 2


_VIDEO_EXTENSIONS = frozenset({
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp",
})

_LAYERED_FORMATS = frozenset({"PSD", "PSB", "XCF"})


def _inspect_jpeg_auxiliary(path: Path) -> dict:
    """Detect JPEG auxiliary structures without exposing sensitive metadata."""
    from kim_jpeg_gainmap import (
        GainMapError,
        inspect_container,
        inspect_dependent_thumbnail_mpf,
        protected_read,
    )

    aux = {
        "gain_map": False,
        "mpf": False,
        "dependent_thumbnail_mpf": False,
        "motion_photo": False,
        "camera_mpf": None,
    }
    try:
        raw = protected_read(str(path))
    except (OSError, ValueError, GainMapError):
        return aux

    try:
        layout = inspect_container(raw)
        if layout is not None:
            aux["mpf"] = True
            items = getattr(layout, "items", None) or ()
            if any(
                "gain" in str(getattr(item, "semantic", "")).lower()
                for item in items
            ):
                aux["gain_map"] = True
            if any(
                "motion" in str(getattr(item, "semantic", "")).lower()
                for item in items
            ):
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


def _inspect_video_via_fd(path: Path, expected_token: tuple) -> dict | None:
    """Probe video streams using an O_NOATIME descriptor and explicit allowlist."""
    from kim_process import check_source, open_inspection_fd, run_bounded_process, source_token

    check_source(path, expected_token)
    fd = open_inspection_fd(path)
    try:
        if source_token(os.fstat(fd)) != expected_token:
            raise ValueError("Source changed before video inspection.")
        result = run_bounded_process(
            [
                "ffprobe",
                "-v", "error",
                "-show_format",
                "-show_streams",
                "-of", "json",
                "-",
            ],
            stdin=fd,
            limit=4 * 1024 * 1024,
            timeout=30,
        )
        if source_token(os.fstat(fd)) != expected_token:
            raise ValueError("Source changed during video inspection.")
    finally:
        os.close(fd)

    check_source(path, expected_token)
    if result.returncode != 0:
        return None

    data = json.loads(result.stdout.decode("utf-8", "replace"))
    fmt = data.get("format") or {}
    streams = []
    for s in data.get("streams") or ():
        stype = s.get("codec_type")
        if stype not in ("video", "audio", "subtitle"):
            continue
        item = {
            "index": s.get("index"),
            "type": stype,
            "codec": s.get("codec_name"),
        }
        if stype == "video":
            for src_key, dst_key in (
                ("profile", "profile"),
                ("pix_fmt", "pix_fmt"),
                ("width", "width"),
                ("height", "height"),
                ("r_frame_rate", "frame_rate"),
                ("color_range", "color_range"),
                ("color_space", "color_space"),
                ("color_transfer", "color_transfer"),
                ("color_primaries", "color_primaries"),
            ):
                if s.get(src_key) is not None:
                    item[dst_key] = s[src_key]
        elif stype == "audio":
            for src_key, dst_key in (
                ("profile", "profile"),
                ("channels", "channels"),
                ("sample_rate", "sample_rate"),
            ):
                if s.get(src_key) is not None:
                    item[dst_key] = s[src_key]
        streams.append(item)

    if not streams:
        return None

    return {
        "container": fmt.get("format_name"),
        "duration_seconds": (
            float(fmt["duration"]) if fmt.get("duration") not in (None, "") else None
        ),
        "streams": streams,
    }


def _inspect_single_file(raw_path: str) -> dict:
    from kim_process import (
        ProcessCancelled,
        check_source,
        checkpoint,
        source_token,
    )

    checkpoint()
    path = Path(raw_path)
    entry: dict = {
        "path": raw_path,
        "status": "failed",
        "kind": None,
        "format": None,
        "width": None,
        "height": None,
        "frames": None,
        "orientation": None,
        "depth": None,
        "colorspace": None,
        "icc_present": False,
        "icc_bytes": 0,
        "auxiliary": None,
        "video": None,
        "pixel_edit_eligible": None,
        "privacy_redacted": True,
    }

    if not path.exists() and not path.is_symlink():
        entry["status"] = "absent"
        entry["error"] = "File does not exist."
        return entry

    try:
        st = path.lstat()
    except OSError as exc:
        entry["status"] = "failed"
        entry["error"] = str(exc)
        return entry

    import stat as stat_mod

    if stat_mod.S_ISLNK(st.st_mode):
        entry["status"] = "unsupported"
        entry["error"] = "Symlink inputs are not supported."
        return entry

    if not stat_mod.S_ISREG(st.st_mode):
        entry["status"] = "unsupported"
        entry["error"] = "Only regular files can be inspected."
        return entry

    token = source_token(st)
    entry["size_bytes"] = st.st_size
    ext = path.suffix.lower()

    # Try video inspection first for video extensions.
    if ext in _VIDEO_EXTENSIONS:
        if shutil.which("ffprobe") is None:
            entry["status"] = "unavailable"
            entry["error"] = "ffprobe is unavailable."
            return entry
        try:
            vid = _inspect_video_via_fd(path, token)
            if vid is not None:
                vstream = next(
                    (s for s in vid["streams"] if s["type"] == "video"), None
                )
                entry.update({
                    "status": "ok",
                    "kind": "video",
                    "format": vid["container"],
                    "width": vstream.get("width") if vstream else None,
                    "height": vstream.get("height") if vstream else None,
                    "colorspace": vstream.get("color_space") if vstream else None,
                    "video": vid,
                    "pixel_edit_eligible": False,
                })
                return entry
            entry["status"] = "failed"
            entry["error"] = "Unreadable or invalid video stream."
            return entry
        except ProcessCancelled:
            raise
        except Exception as exc:
            entry["status"] = "failed"
            entry["error"] = str(exc)
            return entry

    # Protected image inspection.
    if shutil.which("magick") is None:
        entry["status"] = "unavailable"
        entry["error"] = "ImageMagick is unavailable."
        return entry

    try:
        from kim_image_encoding import inspect_image_source, inspect_protected_icc

        res = inspect_image_source(
            path,
            token,
            fields="%m|%w|%h|%n|%[orientation]|%z|%[colorspace]\n",
            timeout=30,
        )
        checkpoint()
        if res.returncode != 0:
            entry["status"] = "failed"
            entry["error"] = (
                res.stderr.decode("utf-8", "replace").strip()[:300]
                or "Image could not be inspected."
            )
            return entry

        lines = [
            ln.strip()
            for ln in res.stdout.decode("utf-8", "replace").splitlines()
            if ln.strip()
        ]
        if not lines:
            entry["status"] = "failed"
            entry["error"] = "Image inspection returned no records."
            return entry

        parts = lines[0].split("|")
        if len(parts) < 7:
            entry["status"] = "failed"
            entry["error"] = "Unexpected image inspection record."
            return entry

        fmt_name = parts[0].upper()
        width = int(parts[1])
        height = int(parts[2])
        frames = int(parts[3])
        orientation = parts[4]
        depth = int(parts[5])
        colorspace = parts[6]

        icc = b""
        try:
            icc = inspect_protected_icc(path, token, timeout=30) or b""
        except ProcessCancelled:
            raise
        except (OSError, ValueError):
            icc = b""

        check_source(path, token)

        aux = _inspect_jpeg_auxiliary(path) if fmt_name == "JPEG" else None
        is_layered = fmt_name in _LAYERED_FORMATS

        entry.update({
            "status": "ok",
            "kind": "layered_document" if is_layered else "image",
            "format": fmt_name,
            "width": width,
            "height": height,
            "frames": frames,
            "orientation": orientation,
            "depth": depth,
            "colorspace": colorspace,
            "icc_present": bool(icc),
            "icc_bytes": len(icc),
            "auxiliary": aux,
            "pixel_edit_eligible": not is_layered,
        })
        return entry
    except ProcessCancelled:
        raise
    except Exception as exc:
        entry["status"] = "failed"
        entry["error"] = str(exc)
        return entry


def build_inspect_report(raw_paths: list[str]) -> tuple[dict, int]:
    from kim_process import ProcessCancelled

    if raw_paths and raw_paths[0] == "--":
        raw_paths = raw_paths[1:]

    if not raw_paths:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": "inspect",
            "status": "error",
            "error": "Usage: kim_all [--json] inspect -- FILE [FILE...]",
        }, 2

    items = []
    cancelled = False
    for raw_path in raw_paths:
        try:
            items.append(_inspect_single_file(raw_path))
        except ProcessCancelled:
            cancelled = True
            items.append({
                "path": raw_path,
                "status": "cancelled",
                "error": "Inspection cancelled.",
            })
            break

    statuses = {item["status"] for item in items}
    if cancelled:
        overall = "cancelled"
        code = 130
    elif statuses == {"ok"}:
        overall = "ok"
        code = 0
    elif "ok" in statuses:
        overall = "partial"
        code = 1
    elif statuses <= {"absent"}:
        overall = "absent"
        code = 1
    elif statuses <= {"unsupported"}:
        overall = "unsupported"
        code = 1
    else:
        overall = "failed"
        code = 1

    return {
        "schema_version": SCHEMA_VERSION,
        "command": "inspect",
        "status": overall,
        "count": len(items),
        "privacy_redacted": True,
        "items": items,
    }, code


_PLAN_ACTIONS = frozenset({"resize", "rotate", "convert", "compress"})


def _parse_plan_args(rest: list[str]) -> tuple[str | None, dict, list[str], str | None]:
    if not rest:
        return None, {}, [], "Usage: kim_all [--json] plan <resize|rotate|convert|compress> [options] -- FILE [FILE...]"

    action = rest[0].lower()
    if action not in _PLAN_ACTIONS:
        return action, {}, [], f"Unsupported plan action: {action} (expected resize, rotate, convert, or compress)"

    if "--" in rest[1:]:
        sep = rest.index("--", 1)
        opt_tokens = rest[1:sep]
        files = rest[sep + 1:]
    else:
        opt_tokens = rest[1:]
        files = []

    opts: dict = {
        "destination": "",
        "collision_policy": "number",
        "format": None,
        "width": None,
        "height": None,
        "percent": None,
        "long_edge": None,
        "degrees": 90,
        "quality": 80,
    }

    i = 0
    while i < len(opt_tokens):
        tok = opt_tokens[i]
        if tok in ("--output-dir", "--destination") and i + 1 < len(opt_tokens):
            opts["destination"] = opt_tokens[i + 1]
            i += 2
        elif tok == "--collision-policy" and i + 1 < len(opt_tokens):
            pol = opt_tokens[i + 1]
            if pol not in ("number", "skip", "block"):
                return action, opts, files, f"Invalid collision policy: {pol}"
            opts["collision_policy"] = pol
            i += 2
        elif tok == "--format" and i + 1 < len(opt_tokens):
            opts["format"] = opt_tokens[i + 1].lower().lstrip(".")
            i += 2
        elif tok == "--width" and i + 1 < len(opt_tokens):
            try:
                opts["width"] = int(opt_tokens[i + 1])
            except ValueError:
                return action, opts, files, f"Invalid --width: {opt_tokens[i + 1]}"
            i += 2
        elif tok == "--height" and i + 1 < len(opt_tokens):
            try:
                opts["height"] = int(opt_tokens[i + 1])
            except ValueError:
                return action, opts, files, f"Invalid --height: {opt_tokens[i + 1]}"
            i += 2
        elif tok == "--percent" and i + 1 < len(opt_tokens):
            try:
                opts["percent"] = float(opt_tokens[i + 1])
            except ValueError:
                return action, opts, files, f"Invalid --percent: {opt_tokens[i + 1]}"
            i += 2
        elif tok == "--long-edge" and i + 1 < len(opt_tokens):
            try:
                opts["long_edge"] = int(opt_tokens[i + 1])
            except ValueError:
                return action, opts, files, f"Invalid --long-edge: {opt_tokens[i + 1]}"
            i += 2
        elif tok in ("--degrees", "--angle") and i + 1 < len(opt_tokens):
            try:
                opts["degrees"] = int(opt_tokens[i + 1]) if "." not in opt_tokens[i + 1] else float(opt_tokens[i + 1])
            except ValueError:
                return action, opts, files, f"Invalid --degrees: {opt_tokens[i + 1]}"
            i += 2
        elif tok == "--quality" and i + 1 < len(opt_tokens):
            try:
                opts["quality"] = int(opt_tokens[i + 1])
            except ValueError:
                return action, opts, files, f"Invalid --quality: {opt_tokens[i + 1]}"
            i += 2
        else:
            return action, opts, files, f"Unknown or incomplete option: {tok}"

    if not files:
        return action, opts, files, f"Usage: kim_all [--json] plan {action} [options] -- FILE [FILE...]"

    return action, opts, files, None


def _plan_via_image_handler(action: str, files: list[str], opts: dict) -> tuple[list[dict], dict]:
    from kim_destination import (
        CollisionBlockedError,
        CollisionSkippedError,
        DestinationReservations,
        allocate_derivative,
        logical_absolute,
    )
    from kim_process import ProcessCancelled, checkpoint
    from kim_recipe_image import ImageHandler

    dest = opts["destination"]
    if dest:
        dest = logical_absolute(dest)

    steps = []
    resolved: dict = {
        "action": action,
        "destination": dest,
        "collision_policy": opts["collision_policy"],
    }

    if action == "convert":
        target_fmt = opts["format"] or "png"
        steps.append({"op": "image.convert", "format": target_fmt, "quality": opts["quality"]})
        resolved["format"] = target_fmt
    elif action == "resize":
        if opts["percent"] is not None:
            steps.append({"op": "image.resize_percent", "percent": int(opts["percent"])})
            resolved["percent"] = opts["percent"]
        elif opts["width"] is not None and opts["height"] is not None:
            steps.append({
                "op": "image.resize",
                "max_width": opts["width"],
                "max_height": opts["height"],
                "upscale": False,
            })
            resolved.update(width=opts["width"], height=opts["height"], upscale=False)
        else:
            edge = opts["long_edge"] or opts["width"] or opts["height"] or 1920
            steps.append({"op": "image.resize_long_edge", "pixels": edge, "upscale": False})
            resolved.update(long_edge=edge, upscale=False)
    elif action == "rotate":
        steps.append({"op": "image.rotate", "degrees": opts["degrees"], "condition": "always"})
        resolved["degrees"] = opts["degrees"]
    elif action == "compress":
        if opts["format"]:
            steps.append({"op": "image.convert", "format": opts["format"], "quality": opts["quality"]})
            resolved["format"] = opts["format"]
        steps.append({
            "op": "image.compress",
            "preset": "custom",
            "quality": opts["quality"],
            "png_level": 6,
            "jpeg_progressive": True,
            "jpeg_optimize": False,
        })
        resolved["quality"] = opts["quality"]

    handler = ImageHandler()
    reserved = DestinationReservations()
    entries = []

    for index, raw_source in enumerate(files, 1):
        checkpoint()
        try:
            source = logical_absolute(raw_source)
        except Exception as exc:
            entries.append({
                "source": raw_source,
                "status": "absent" if not Path(raw_source).exists() else "failed",
                "target": None,
                "format": None,
                "width": None,
                "height": None,
                "collision": False,
                "warnings": [],
                "error": str(exc),
            })
            continue

        if not Path(source).exists():
            entries.append({
                "source": source,
                "status": "absent",
                "target": None,
                "format": None,
                "width": None,
                "height": None,
                "collision": False,
                "warnings": [],
                "error": "File does not exist.",
            })
            continue

        try:
            state = handler.plan(Path(source), steps, index)
            ext = state.get("extension") or Path(source).suffix.lstrip(".")
            stem = Path(source).stem
            seed = f"{stem}_{action}.{ext}" if ext else f"{stem}_{action}"
            target, _ = allocate_derivative(
                source,
                seed,
                dest,
                reserved,
                collision_policy=opts["collision_policy"],
            )
            props = state.get("properties") or {}
            warns = list(state.get("warnings") or ())
            collided = Path(target).name != seed
            if collided:
                warns.append(f"Filename collision: planned output numbered as {Path(target).name}.")
            entries.append({
                "source": source,
                "status": "ok",
                "target": target,
                "format": state.get("format"),
                "width": props.get("width"),
                "height": props.get("height"),
                "collision": collided,
                "warnings": warns,
                "error": None,
            })
        except (CollisionSkippedError, CollisionBlockedError) as exc:
            entries.append({
                "source": source,
                "status": "blocked" if isinstance(exc, CollisionBlockedError) else "skipped",
                "target": None,
                "format": None,
                "width": None,
                "height": None,
                "collision": True,
                "warnings": [],
                "error": str(exc),
            })
        except ProcessCancelled:
            raise
        except Exception as exc:
            entries.append({
                "source": source,
                "status": "failed",
                "target": None,
                "format": None,
                "width": None,
                "height": None,
                "collision": False,
                "warnings": [],
                "error": str(exc),
            })

    return entries, resolved


def build_plan_report(rest: list[str]) -> tuple[dict, int]:
    from kim_process import ProcessCancelled

    action, opts, files, err = _parse_plan_args(rest)
    if err is not None:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": "plan",
            "action": action,
            "authorizes_execution": False,
            "status": "unsupported" if action and action not in _PLAN_ACTIONS else "error",
            "error": err,
        }, 2

    try:
        entries, resolved = _plan_via_image_handler(action, files, opts)
    except ProcessCancelled:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": "plan",
            "action": action,
            "authorizes_execution": False,
            "status": "cancelled",
            "error": "Planning cancelled.",
        }, 130
    except Exception as exc:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": "plan",
            "action": action,
            "authorizes_execution": False,
            "status": "failed",
            "error": str(exc),
        }, 1

    statuses = {e["status"] for e in entries}
    if statuses == {"ok"}:
        overall = "ok"
        code = 0
    elif "ok" in statuses:
        overall = "partial"
        code = 1
    else:
        overall = "failed"
        code = 1

    return {
        "schema_version": SCHEMA_VERSION,
        "command": "plan",
        "action": action,
        "authorizes_execution": False,
        "status": overall,
        "count": len(entries),
        "resolved_settings": resolved,
        "entries": entries,
    }, code


_QUALIFIED_VIDEO_ENCODERS = ("libx264", "libx265", "libsvtav1", "libaom-av1", "exr")
_LAYERED_CODERS = frozenset({"PSD", "PSB", "XCF"})
_CAPABILITY_SCOPES = frozenset({"all", "formats", "video", "preservation"})


def build_capabilities_report(scope: str = "all") -> tuple[dict, int]:
    from kim_process import ProcessCancelled

    if scope not in _CAPABILITY_SCOPES:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": "capabilities",
            "status": "unsupported",
            "error": f"Unknown capabilities scope: {scope} (expected all, formats, video, or preservation)",
        }, 2

    payload: dict = {
        "schema_version": SCHEMA_VERSION,
        "command": "capabilities",
        "scope": scope,
        "status": "ok",
    }

    magick_status = "unavailable"
    ffmpeg_status = "unavailable"

    if scope in ("all", "formats", "preservation"):
        magick_formats = {}
        try:
            from kim_image_encoding import (
                conversion_coder_supported,
                magick_format_registry,
                reference_jxl_available,
            )

            registry = magick_format_registry(timeout=8)
            magick_status = "ok"
            for coder in (
                "JPEG", "PNG", "WEBP", "AVIF", "HEIC", "TIFF",
                "GIF", "BMP", "JXL", "SVG", "PSD", "PDF", "APNG",
            ):
                backend_read = bool(conversion_coder_supported(registry, coder, "read"))
                backend_write = bool(conversion_coder_supported(registry, coder, "write"))
                qualified_write = bool(coder != "APNG" and backend_write)
                if coder == "JXL":
                    qualified_write = bool(reference_jxl_available())
                magick_formats[coder] = {
                    "backend_read": backend_read,
                    "backend_write": backend_write,
                    "qualified_conversion_write": qualified_write,
                    "qualified_pixel_edit": (
                        coder not in _LAYERED_CODERS and coder not in ("PDF", "SVG", "APNG")
                        and backend_read and qualified_write
                    ),
                }
        except ProcessCancelled:
            raise
        except Exception:
            magick_status = "unavailable"

        jxl_ref = False
        try:
            from kim_image_encoding import reference_jxl_available

            jxl_ref = bool(reference_jxl_available())
        except Exception:
            jxl_ref = False

        if scope in ("all", "formats"):
            payload["imagemagick"] = {
                "status": magick_status,
                "formats": magick_formats,
                "reference_jxl_available": jxl_ref,
            }

    if scope in ("all", "video"):
        ffmpeg_encoders = []
        qualified_video = {}
        try:
            from kim_video_process import ffmpeg_video_encoders

            encoder_set = ffmpeg_video_encoders()
            ffmpeg_encoders = sorted(encoder_set)
            ffmpeg_status = "ok"
            for enc in _QUALIFIED_VIDEO_ENCODERS:
                qualified_video[enc] = enc in encoder_set
        except ProcessCancelled:
            raise
        except Exception:
            ffmpeg_status = "unavailable"
            for enc in _QUALIFIED_VIDEO_ENCODERS:
                qualified_video[enc] = False

        payload["ffmpeg"] = {
            "status": ffmpeg_status,
            "ffprobe_available": shutil.which("ffprobe") is not None,
            "video_encoders": ffmpeg_encoders,
            "qualified_encoders": qualified_video,
        }

    if scope in ("all", "preservation"):
        exiftool_ok = shutil.which("exiftool") is not None
        payload["preservation"] = {
            "exiftool_available": exiftool_ok,
            "ordinary_raster": "qualified" if (magick_status == "ok" and exiftool_ok) else "unavailable",
            "layered_documents": "conversion-only",
            "raw": "inspect-only",
            "ultrahdr_gainmap": "proportional-resize-qualified",
            "dependent_thumbnail_mpf": "qualified-gopro-only-for-gps",
            "samsung_descriptive_sef": "qualified",
            "note": "Backend encoder availability does not independently authorize derivative preservation.",
        }

    if scope == "formats" and magick_status != "ok":
        payload["status"] = "unavailable"
    elif scope == "video" and ffmpeg_status != "ok":
        payload["status"] = "unavailable"
    elif scope == "all" and magick_status != "ok" and ffmpeg_status != "ok":
        payload["status"] = "unavailable"

    return payload, 0


def _print_text(payload: dict) -> None:
    cmd = payload.get("command")
    if payload.get("error") and payload.get("status") != "ok":
        print(payload["error"], file=sys.stderr)
        if cmd not in ("doctor", "version", "config"):
            return

    if cmd == "version":
        print(f"Product: {payload['product']}")
        print(f"Install mode: {payload['install_mode']} ({payload['build_state']})")
        print(f"Version: {payload['version'] or 'unknown'}")
        print(f"Revision: {payload['revision'] or 'unknown'}")
        print(f"Build SHA-256: {payload['build_sha256'] or 'none'}")
        print(f"Runtime dir: {payload['runtime_dir']}")
        print(f"Python: {payload['python_version']}")
    elif cmd == "actions":
        for item in payload["actions"]:
            print(f"{item['id']:18} [{item['category']:10}] {item['summary']}")
    elif cmd == "doctor":
        b = payload["build"]
        print(f"Status: {payload['status']}")
        print(f"Install mode: {b['install_mode']} ({b['build_state']})")
        print(f"Revision: {b['revision'] or 'unknown'}")
        print(f"Runtime dir: {b['runtime_dir']}")
        counts = payload["runtime_integrity"]["counts"]
        print(
            "Integrity: "
            f"verified={counts['verified']} changed={counts['changed']} "
            f"missing={counts['missing']} unsafe={counts['unsafe']}"
        )
        for issue in payload["runtime_integrity"]["issues"]:
            print(f"  ISSUE {issue['status']}: {issue['file']} ({issue['detail']})")
        if payload["missing_required_dependencies"]:
            print("Missing required: " + ", ".join(payload["missing_required_dependencies"]))
        for menu in payload["service_menus"]:
            print(f"Service menus ({menu['directory']}): {menu['count']}")
        if payload["duplicate_installations"]:
            print("Multiple installations: " + ", ".join(payload["duplicate_installations"]))
    elif cmd == "config":
        for e in payload.get("entries", []):
            flag = "" if e["valid"] else " [INVALID]"
            print(f"{e['key']:32} = {e['value']!r} ({e['source']}){flag}")
    elif cmd == "inspect":
        for item in payload.get("items", []):
            if item["status"] == "ok":
                if item.get("kind") == "video":
                    print(
                        f"{item['path']}: ok video {item['format']} "
                        f"{item['width']}x{item['height']} "
                        f"streams={len(item['video']['streams'])}"
                    )
                else:
                    aux = item.get("auxiliary") or {}
                    aux_tags = [k for k in ("gain_map", "mpf", "dependent_thumbnail_mpf", "motion_photo") if aux.get(k)]
                    aux_text = f" aux={','.join(aux_tags)}" if aux_tags else ""
                    print(
                        f"{item['path']}: ok {item['kind']} {item['format']} "
                        f"{item['width']}x{item['height']} {item['depth']}-bit "
                        f"{item['colorspace']} orient={item['orientation']} "
                        f"icc={'yes' if item['icc_present'] else 'no'}{aux_text}"
                    )
            else:
                print(f"{item['path']}: {item['status']} ({item.get('error', '')})")
    elif cmd == "plan":
        for e in payload.get("entries", []):
            if e["status"] == "ok":
                dims = f" {e['width']}x{e['height']}" if e.get("width") and e.get("height") else ""
                col = " [collision]" if e.get("collision") else ""
                print(f"{e['source']} -> {e['target']}{dims}{col}")
            else:
                print(f"{e['source']}: {e['status']} ({e.get('error', '')})")
    elif cmd == "capabilities":
        if "imagemagick" in payload:
            print(f"ImageMagick: {payload['imagemagick']['status']}")
            for coder, info in sorted(payload["imagemagick"]["formats"].items()):
                print(
                    f"  {coder:6} read={'yes' if info['backend_read'] else 'no':3} "
                    f"write={'yes' if info['backend_write'] else 'no':3} "
                    f"qualified_write={'yes' if info['qualified_conversion_write'] else 'no':3} "
                    f"pixel_edit={'yes' if info['qualified_pixel_edit'] else 'no'}"
                )
        if "ffmpeg" in payload:
            print(
                f"FFmpeg: {payload['ffmpeg']['status']} "
                f"({len(payload['ffmpeg']['video_encoders'])} video encoders, "
                f"ffprobe={'yes' if payload['ffmpeg']['ffprobe_available'] else 'no'})"
            )
            for enc, avail in sorted(payload["ffmpeg"]["qualified_encoders"].items()):
                print(f"  {enc:12} {'available' if avail else 'unavailable'}")
        if "preservation" in payload:
            p = payload["preservation"]
            print(f"Preservation (exiftool={'yes' if p['exiftool_available'] else 'no'}):")
            print(f"  ordinary_raster: {p['ordinary_raster']}")
            print(f"  layered_documents: {p['layered_documents']}")
            print(f"  raw: {p['raw']}")
            print(f"  ultrahdr_gainmap: {p['ultrahdr_gainmap']}")
            print(f"  samsung_descriptive_sef: {p['samsung_descriptive_sef']}")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = False
    if args and args[0] == "--json":
        as_json = True
        args = args[1:]

    if not args:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "command": "cli",
            "status": "error",
            "error": "Missing CLI subcommand.",
        }
        code = 2
    else:
        cmd, rest = args[0], args[1:]
        if cmd in ("version", "--version"):
            payload, code = build_version_report()
        elif cmd == "actions":
            payload, code = build_actions_report()
        elif cmd == "doctor":
            payload, code = build_doctor_report()
        elif cmd == "config":
            payload, code = build_config_report(rest)
        elif cmd == "inspect":
            payload, code = build_inspect_report(rest)
        elif cmd == "plan":
            payload, code = build_plan_report(rest)
        elif cmd == "capabilities":
            scope = rest[0] if rest else "all"
            payload, code = build_capabilities_report(scope)
        else:
            payload, code = {
                "schema_version": SCHEMA_VERSION,
                "command": cmd,
                "status": "unsupported",
                "error": f"Unknown CLI subcommand: {cmd}",
            }, 2

    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        _print_text(payload)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
