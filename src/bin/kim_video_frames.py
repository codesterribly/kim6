"""Create-only video frame extraction and contact sheet workflow."""

import argparse
import math
import os
from pathlib import Path
import re

import sys

from kim_destination import (
    DestinationReservations,
    allocate_derivative,
    split_name,
    validate_shared_directory,
    verify_entry,
)
from kim_process import (
    ProcessCancelled,
    checkpoint,
    run_bounded_process,
    validate_workflow_component,
)
from kim_video_workflow import (
    selected_sources,
    check_source,
    inspect_video_batch,
    run_batch,
    parse_video_launcher_arguments,
)
from kim_video_process import protected_video_command

ACTION_NAMES = {
    "single": "Extract Video Frame",
    "thumbnail": "Extract Video Thumbnail",
    "contact": "Create Video Contact Sheet",
}


def timestamp_seconds(value):
    if not re.fullmatch(
        r"[0-9]{2,}:[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,3})?",
        value,
    ):
        raise ValueError("Use HH:MM:SS or HH:MM:SS.sss.")

    hours, minutes, seconds = value.split(":")
    result = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    if not math.isfinite(result):
        raise ValueError("Invalid timestamp.")

    return result


def video_naming_preferences():
    """Read one validated filename-preference snapshot."""
    from kim_settings_file import read_affix_preferences

    keys = {
        "frame": "KIM_AFFIX_FRAME",
        "thumbnail": "KIM_AFFIX_THUMBNAIL",
        "contact-sheet": "KIM_AFFIX_CONTACT_SHEET",
    }

    defaults = {
        preference: label
        for label, preference in keys.items()
    }

    values = read_affix_preferences(defaults)

    return {
        "naming_position": values["KIM_NAME_AFFIX_POSITION"],
        "affixes": {
            label: values[preference]
            for label, preference in keys.items()
        },
    }


def filename_seed(source, mode, fmt, timestamp, position="suffix",
                  affixes=None):
    """Preserve video-specific timestamp naming."""
    affixes = affixes or {}

    if mode == "single":
        tag = affixes.get("frame", "frame")
        tag += "-" + timestamp.replace(":", "-")
    elif mode == "thumbnail":
        tag = affixes.get("thumbnail", "thumbnail")
    else:
        tag = affixes.get("contact-sheet", "contact-sheet")

    stem, _ = split_name(source)

    if position not in ("prefix", "suffix"):
        raise ValueError("Invalid filename affix position.")

    name = (
        tag + "_" + stem
        if position == "prefix"
        else stem + "_" + tag
    ) + "." + fmt

    return validate_workflow_component(name)


def validate_output_filename(filename, fmt):
    """Validate an exact, user-specified derivative filename."""
    validate_workflow_component(filename)

    if filename != filename.strip():
        raise ValueError(
            "Filename cannot start or end with spaces."
        )

    if Path(filename).suffix.lower() != "." + fmt:
        raise ValueError(
            f"Filename must end in .{fmt}."
        )

    if not Path(filename).stem:
        raise ValueError("Enter an output filename.")

    return filename


def build_plan(sources, config, destination):
    """Freeze exact approved targets and retain excluded selections."""
    destination = validate_shared_directory(
        destination, preserve_alias=True
    )

    reserved = DestinationReservations()
    entries = {}
    filenames = config.get("filenames", {})

    # Reserve explicit filenames before automatic names.
    # An automatic output must not take a custom filename.
    ordered = sorted(
        sources,
        key=lambda record: record["source"] not in filenames,
    )

    for source in ordered:
        checkpoint()

        entry = dict(source)
        entry.update(
            status="error",
            publication="create",
            mode=config["mode"],
            format=config["format"],
            target="",
            when="",
            size="",
            detail="",
        )

        try:
            if entry.get("error"):
                raise ValueError(entry["error"])

            check_source(entry)
            info = entry["info"]
            mode = config["mode"]

            if mode == "single":
                timestamp = config["times"].get(
                    entry["source"], config["at"]
                )
                seconds = timestamp_seconds(timestamp)

                if seconds >= info["duration"]:
                    raise ValueError(
                        "Requested timestamp is outside this video."
                    )

                entry["when"] = timestamp
                entry["sample"] = seconds
                entry["detail"] = "Source-resolution frame."

            elif mode == "thumbnail":
                seconds = info["duration"] / 2
                entry["sample"] = seconds
                from kim_video_contactsheet import contact_time_label

                entry["when"] = contact_time_label(seconds)
                entry["detail"] = "Automatic midpoint frame."

            else:
                from kim_video_contactsheet import contact_interval, contact_time_label

                start, end = contact_interval(config, info)

                entry["when"] = (
                    contact_time_label(start)
                    + " to "
                    + contact_time_label(end)
                )

                entry["detail"] = (
                    f'{config["columns"] * config["rows"]} frames; '
                    f'{config["fit"]} placement.'
                )

            if mode == "contact":
                from kim_video_contactsheet import contact_dimensions

                width, height = contact_dimensions(config)
            else:
                width, height = (
                    info["display_width"],
                    info["display_height"],
                )

            if width is None or height is None:
                raise ValueError(
                    "Unsupported non-orthogonal video display rotation."
                )

            entry["size"] = f"{width}x{height}"

            custom = entry["source"] in filenames

            if custom:
                seed = validate_output_filename(
                    filenames[entry["source"]],
                    config["format"],
                )
            else:
                seed = filename_seed(
                    entry["source"],
                    mode,
                    config["format"],
                    entry["when"],
                    config.get("naming_position", "suffix"),
                    config.get("affixes"),
                )

            target, snapshot = allocate_derivative(
                entry["source"],
                seed,
                destination,
                reserved,
                collision_policy="block" if custom else "number",
            )

            entry["target"] = str(target)
            entry["destination"] = snapshot

            if entry["destination"]["entry"] is not None:
                raise ValueError("Output filename is occupied.")

            entry["status"] = "change"
            verify_entry(entry)

        except ProcessCancelled:
            raise

        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)
            entry["detail"] = str(exc)

        entries[entry["source"]] = entry

    return [
        entries[source["source"]]
        for source in sources
    ]


def verify_image(path, fmt, expected_size=None):
    """Independently verify encoded type, geometry and full decoding."""
    from kim_trace import phase_scope

    with phase_scope("verification"):
        result = run_bounded_process(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=codec_name,width,height",
                "-of", "csv=p=0",
                "-i", str(path),
            ],
            limit=1024 * 1024,
            timeout=90,
        )

        if result.returncode:
            raise ValueError("Unable to inspect the encoded image.")

        codec, width, height = (
            result.stdout.decode("utf-8").strip().split(",")
        )

        dimensions = (int(width), int(height))

        if (
            codec != {"jpg": "mjpeg", "png": "png"}[fmt]
            or min(dimensions) <= 0
        ):
            raise ValueError("Unexpected encoded image format.")

        if expected_size and dimensions != expected_size:
            raise ValueError("Encoded image dimensions changed.")

        result = run_bounded_process(
            [
                "ffmpeg", "-hide_banner", "-v", "error",
                "-xerror", "-nostdin",
                "-i", str(path),
                "-map", "0:v:0", "-f", "null", "-",
            ],
            limit=1024 * 1024,
            timeout=150,
        )

        if result.returncode:
            raise ValueError("Encoded image failed complete decoding.")


def render_frame(entry, config, output, cancelled, progress):
    from kim_trace import phase_scope

    with phase_scope("execution"):
        return _render_frame(entry, config, output, cancelled, progress)


def _render_frame(entry, config, output, cancelled, progress):
    progress("Extracting video frames")

    if entry["mode"] == "contact":
        from kim_video_contactsheet import (
            contact_compose,
            contact_dimensions,
            contact_extract,
            write_contact_image,
        )

        frames = contact_extract(
            entry["source"],
            config,
            entry["info"],
            max(config["width"], config["height"]),
            cancelled,
        )

        checkpoint()
        progress("Composing contact sheet")

        image = contact_compose(
            config, entry["info"], frames
        )

        checkpoint()
        progress("Encoding contact sheet")

        write_contact_image(output, config, image)

        dimensions = contact_dimensions(config)

    else:
        arguments = [
            "ffmpeg", "-hide_banner", "-v", "error",
            "-nostdin", "-n",
            "-ss", f'{entry["sample"]:.6f}',
            "-i", entry["source"],
            "-map", "0:v:0",
            "-frames:v", "1",
        ]

        if entry["format"] == "jpg":
            arguments += ["-q:v", "2"]

        arguments += [
            "-f", "image2", str(output)
        ]

        result = protected_video_command(
            entry["source"],
            arguments,
            expected=entry["identity"],
            timeout=180,
        )

        if result.returncode:
            raise ValueError(
                result.stderr.decode(
                    "utf-8", "replace"
                ).strip()
                or "Video frame extraction failed."
            )

        dimensions = (
            entry["info"]["display_width"],
            entry["info"]["display_height"],
        )

    checkpoint()
    progress("Verifying encoded image")

    verify_image(
        output, entry["format"], dimensions
    )


def review_records(entries):
    return [
        [
            entry["source"],
            entry["when"],
            entry["size"],
            entry["format"],
            entry["target"],
            "Ready" if entry["status"] == "change" else "Blocked",
            entry["detail"],
            entry["mode"],
        ]
        for entry in entries
    ]


def cli(arguments):
    parser = argparse.ArgumentParser(
        description="Extract images from videos."
    )

    parser.add_argument(
        "--mode", required=True,
        choices=("single", "thumbnail", "contact")
    )
    parser.add_argument("--at", default="00:00:01")
    parser.add_argument(
        "--format", default="png", choices=("png", "jpg")
    )
    parser.add_argument("--grid", default="3x3")
    parser.add_argument("--interactive", action="store_true")
    args, graphical, app = parse_video_launcher_arguments(
        parser, arguments,
    )

    from PySide6.QtWidgets import QDialog
    from kim_video_dialog import frame_options, frame_review

    sources = selected_sources(args.sources)
    paths = [entry["source"] for entry in sources]

    config = {
        "mode": args.mode,
        "format": args.format,
        "at": args.at,
        "times": {},
    }

    if args.mode == "contact":
        from kim_video_contactsheet import CONTACT_DEFAULTS, validate_contact_settings

        columns, rows = map(int, args.grid.split("x"))

        config.update(CONTACT_DEFAULTS)
        config.update(
            mode=args.mode,
            format=args.format,
            columns=columns,
            rows=rows,
        )

        validate_contact_settings(config)

    from kim_destination import (
        preferred_destination_from_settings,
    )

    config.update(video_naming_preferences())

    destination = preferred_destination_from_settings(
        validate=False
    )

    observations = {}

    while True:
        from kim_video_process import contact_probe

        inspected = inspect_video_batch(
            sources, contact_probe, observations, graphical
        )

        observations.update({
            entry["source"]: entry["info"]
            for entry in inspected if "info" in entry
        })

        if graphical and args.interactive:
            if args.mode == "contact":
                from kim_video_contactsheet import VideoContactDesigner

                designer = VideoContactDesigner(
                    args.grid, args.format, paths,
                    previous=config if observations else None,
                    destination=destination,
                    naming=config,
                    inspected=inspected,
                )

                if designer.exec() != QDialog.Accepted:
                    return 130

                config.update(designer.approved_settings)

                destination = config.pop("destination")

                observations.update(
                    designer.approved_observations
                )

            else:
                settings = frame_options(
                    args.mode,
                    config["at"],
                    config["format"],
                    paths,
                    previous=config,
                    inspected=inspected,
                )

                if settings is None:
                    return 130

                config.update(settings)

        while True:
            entries = build_plan(
                inspected, config, destination
            )

            if not graphical:
                break

            def rename_filename(source, name):
                candidate = dict(config)
                filenames = dict(config.get("filenames", {}))

                if name:
                    filenames[source] = name
                else:
                    filenames.pop(source, None)

                candidate["filenames"] = filenames

                revised = build_plan(
                    inspected, candidate, destination
                )

                previously_ready = {
                    entry["source"] for entry in entries
                    if entry["status"] == "change"
                }

                for entry in revised:
                    if (
                        entry["source"] in previously_ready
                        and entry["status"] != "change"
                    ):
                        return entry.get(
                            "error", "Output filename unavailable."
                        )

                config["filenames"] = filenames
                return None

            def revalidate_destination():
                try:
                    revised = build_plan(
                        inspected, config, destination
                    )
                except (OSError, ValueError):
                    return False
                return [
                    (
                        item["source"], item["target"],
                        item["status"], item["detail"],
                    )
                    for item in revised
                ] == [
                    (
                        item["source"], item["target"],
                        item["status"], item["detail"],
                    )
                    for item in entries
                ]

            answer = frame_review(
                review_records(entries),
                destination,
                config if args.mode == "contact" else None,
                allow_back=args.interactive,
                rename_filename=(
                    rename_filename
                    if args.mode == "contact" and len(paths) > 1
                    else None
                ),
                revalidate=revalidate_destination,
            )

            if answer is None:
                return 130

            if answer[0] == "destination":
                destination = answer[1]
                continue

            if answer[0] == "filename":
                continue

            break

        if graphical and answer[0] == "back":
            continue

        break

    return run_batch(
        entries, config, graphical,
        action=ACTION_NAMES[config["mode"]],
        render=render_frame,
    )


def main():
    from kim_video_workflow import video_main

    return video_main(
        lambda: cli(sys.argv[1:]),
        'KIMng - Video frames',
        always_stderr=True,
    )


if __name__ == "__main__":
    raise SystemExit(main())
