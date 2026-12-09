"""Protected, reviewed animated GIF derivatives of videos."""

import json
import math
from pathlib import Path
import re

from kim_destination import validate_shared_directory

from kim_preview import (
    allocate_derivative,
    verify_entry,
)

from kim_process import (
    ProcessCancelled,
    checkpoint,
    run_bounded_process,
)

from kim_video_frames import (
    timestamp_seconds,
    validate_output_filename,
)

from kim_video_contactsheet import contact_probe
from kim_video_process import protected_video_command
from kim_video_process import encode_with_progress
from kim_video_workflow import check_source


GIF_DEFAULTS = {
    "start": "00:00:00",
    "duration": "3",
    "fps": "10",
    "width": "480",
    "loop": "infinite",
}

ACTION_NAME = "Create Animated GIF"

MAX_FRAMES = 360
MAX_PIXEL_FRAMES = 200_000_000


def validate_gif_settings(config):
    start = timestamp_seconds(
        str(config["start"])
    )

    raw_duration = str(config["duration"])

    if not re.fullmatch(
        r"(?:[0-9]+(?:\.[0-9]{1,3})?|\.[0-9]{1,3})",
        raw_duration,
    ):
        raise ValueError(
            "Enter a GIF duration in seconds."
        )

    duration = float(raw_duration)

    if not 0 < duration <= 15:
        raise ValueError(
            "GIF duration must be greater than 0 "
            "and at most 15 seconds."
        )

    raw_fps = str(config["fps"])
    raw_width = str(config["width"])

    if raw_fps not in ("10", "12", "15", "24"):
        raise ValueError(
            "GIF frame rate must be 10, 12, 15 or 24 FPS."
        )

    if raw_width not in ("320", "480", "640", "800"):
        raise ValueError(
            "GIF width must be 320, 480, 640 or 800 pixels."
        )

    fps = int(raw_fps)
    width = int(raw_width)

    loop = config["loop"]

    if loop not in ("infinite", "once"):
        raise ValueError(
            "Invalid GIF looping mode."
        )

    if duration * fps > MAX_FRAMES:
        raise ValueError(
            "GIF request exceeds 360 frames."
        )

    if math.ceil(duration * fps) < 2:
        raise ValueError(
            "GIF requires at least two animation frames."
        )

    return {
        "start": start,
        "duration": duration,
        "fps": fps,
        "width": width,
        "loop": loop,
    }


def gif_geometry(info, settings):
    iw = info.get("display_width")
    ih = info.get("display_height")

    if not iw or not ih:
        raise ValueError(
            "Unsupported video display orientation."
        )

    width = min(settings["width"], iw)

    # Explicit geometry shared by the reviewed plan
    # and FFmpeg filter. GIF does not require an even
    # width, but retain the established even height.
    height = max(
        2,
        2 * math.floor(
            ih * width / iw / 2 + 0.5
        ),
    )

    frames = (
        math.floor(
            settings["duration"] * settings["fps"]
        ) + 1
    )

    workload = width * height * frames

    if workload > MAX_PIXEL_FRAMES:
        raise ValueError(
            "GIF request exceeds the 200 million "
            "output pixel-frame work limit. "
            "Lower the frame rate, width or duration."
        )

    return width, height, frames


def gif_preferences():
    from kim_settings_file import read_affix_preferences

    preferences = read_affix_preferences({
        "KIM_AFFIX_ANIMATED": "animated",
    })

    return {
        "position": preferences[
            "KIM_NAME_AFFIX_POSITION"
        ],
        "affix": preferences[
            "KIM_AFFIX_ANIMATED"
        ],
    }


def build_gif_plan(sources, config, destination):
    destination = validate_shared_directory(
        destination, preserve_alias=True
    )

    settings = validate_gif_settings(config)

    names = config.get("filenames", {})
    naming = config["naming"]

    reserved = set()
    entries = {}

    for record in sorted(
        sources,
        key=lambda item: item["source"] not in names,
    ):
        checkpoint()

        entry = dict(record)

        entry.update(
            status="error",
            publication="create",
            mode="gif",
            format="gif",
            target="",
            detail="",
        )

        entries[entry["source"]] = entry

        try:
            if record.get("error"):
                raise ValueError(record["error"])

            check_source(entry)

            info = entry["info"]

            start = settings["start"]
            duration = settings["duration"]

            if (
                start >= info["duration"]
                or start + duration > info["duration"]
            ):
                raise ValueError(
                    "GIF interval exceeds video duration. "
                    "Shorten the requested interval."
                )

            width, height, frames = gif_geometry(
                info, settings
            )

            stem = Path(entry["source"]).stem
            affix = naming["affix"]

            seed = (
                f"{affix}_{stem}"
                if naming["position"] == "prefix"
                else f"{stem}_{affix}"
            ) + ".gif"

            custom = names.get(entry["source"])

            if custom is not None:
                validate_output_filename(
                    custom, "gif"
                )
                seed = custom

            target, snapshot = allocate_derivative(
                entry["source"],
                seed,
                destination,
                reserved,
                collision_policy=(
                    "block"
                    if custom is not None
                    else "number"
                ),
            )

            entry.update(
                status="change",
                target=str(target),
                destination=snapshot,
                entry=None,
                settings=dict(settings),
                width=width,
                height=height,
                frame_bound=frames,
                size=f"{width}x{height}",
                detail=(
                    f"{duration:g} seconds at "
                    f"{settings['fps']} FPS. "
                    + (
                        "Loop continuously."
                        if settings["loop"] == "infinite"
                        else "Play once."
                    )
                    + " Audio is omitted."
                ),
            )

            verify_entry(entry)

        except ProcessCancelled:
            raise

        except Exception as exc:
            checkpoint()

            entry.update(
                status="error",
                detail=str(exc),
                error=str(exc),
            )

    return [
        entries[record["source"]]
        for record in sources
    ]


def verify_gif(entry, output, progress):
    settings = entry["settings"]

    progress("Inspecting GIF frames and geometry")

    result = run_bounded_process(
        [
            "ffprobe", "-v", "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,"
            "nb_read_frames:format=format_name,duration",
            "-of", "json",
            "-i", str(output),
        ],
        limit=2 * 1024 * 1024,
        timeout=180,
    )

    if result.returncode:
        raise ValueError(
            "Unable to inspect encoded GIF."
        )

    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    container = data.get("format", {})

    if (
        len(streams) != 1
        or streams[0].get("codec_type") != "video"
        or streams[0].get("codec_name") != "gif"
        or container.get("format_name") != "gif"
    ):
        raise ValueError(
            "Unexpected GIF format or stream inventory."
        )

    video = streams[0]

    if (
        video.get("width") != entry["width"]
        or video.get("height") != entry["height"]
    ):
        raise ValueError(
            "Encoded GIF geometry differs from review."
        )

    frames = int(
        video.get("nb_read_frames", "0")
    )

    if not (
        max(
            2,
            math.floor(
                settings["duration"] * settings["fps"]
            ),
        )
        <= frames
        <= MAX_FRAMES
    ):
        raise ValueError(
            "Invalid GIF animation frame count."
        )

    duration = float(
        container.get("duration", "nan")
    )

    if (
        not math.isfinite(duration)
        or abs(duration - settings["duration"])
            > 1 / settings["fps"] + 0.001
    ):
        raise ValueError(
            "Encoded GIF duration differs from review."
        )

    progress("Checking GIF looping")

    from kim_composition import gif_loop_iterations

    loops = gif_loop_iterations(output, frames)

    expected = (
        0 if settings["loop"] == "infinite"
        else 1
    )

    if loops != expected:
        raise ValueError(
            "Encoded GIF looping differs from review."
        )

    progress("Decoding complete animation")

    decoded = run_bounded_process(
        [
            "ffmpeg", "-hide_banner",
            "-v", "error", "-xerror",
            "-nostdin",
            "-i", str(output),
            "-map", "0:v:0",
            "-f", "null", "-",
        ],
        limit=2 * 1024 * 1024,
        timeout=180,
    )

    if decoded.returncode:
        raise ValueError(
            "Encoded GIF failed complete decoding."
        )


def render_gif(entry, config, output, cancelled, progress):
    checkpoint()

    settings = entry["settings"]

    fps = settings["fps"]
    width = entry["width"]
    height = entry["height"]

    # Limit the palette generator to the selected
    # interval, rather than processing the entire source.
    filters = (
        f"fps={fps},"
        f"scale={width}:{height}:flags=lanczos,"
        "split[s0][s1];"
        "[s0]palettegen=stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=sierra2_4a"
    )

    progress("Generating palette and encoding GIF")

    result = encode_with_progress(
        entry["source"],
        [
            "ffmpeg", "-hide_banner",
            "-v", "error", "-nostdin", "-n",
            "-ss", f"{settings['start']:.3f}",
            "-t", f"{settings['duration']:.3f}",
            "-i", entry["source"],
            "-map", "0:v:0",
            "-an", "-sn", "-dn",
            "-vf", filters,
            "-loop",
            "0"
                if settings["loop"] == "infinite"
                else "-1",
            "-f", "gif",
            str(output),
        ],
        expected=entry["identity"],
        output=output,
        duration=entry["settings"]["duration"],
        progress=progress,
        timeout=1800,
    )

    if result.returncode:
        raise ValueError(
            result.stderr.decode(
                "utf-8", "replace"
            ).strip()
            or "GIF encoding failed."
        )

    checkpoint()

    verify_gif(entry, output, progress)


GIF_REVIEW_COLUMNS = (
    "Source video",
    "Sampling interval",
    "Frame rate",
    "Output size",
    "Loop",
    "Output filename",
    "Destination",
    "Status",
)

GIF_REVIEW_WIDTHS = (
    210, 165, 100, 110, 100, 235, 210, 85,
)


def gif_review_values(entry, config):
    target = entry.get("target")
    settings = entry.get("settings", {})

    return (
        Path(entry["source"]).name,
        (
            f"{config['start']} + "
            f"{settings['duration']:g} s"
            if settings else ""
        ),
        (
            f"{settings['fps']} FPS"
            if settings else ""
        ),
        entry.get("size", ""),
        (
            "Infinite"
            if settings.get("loop") == "infinite"
            else "Once"
        ) if settings else "",
        Path(target).name if target else "",
        str(Path(target).parent) if target else "",
        {
            "change": "Ready",
            "error": "Blocked",
            "skip": "Skipped",
        }.get(entry["status"], entry["status"]),
    )


def gif_source_fields(form, sources):
    from kim_video_workflow_ui import format_video_duration

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    if len(sources) == 1:
        record = sources[0]
        info = record.get("info", {})

        name = QLabel(Path(record["source"]).name)
        name.setTextFormat(Qt.PlainText)
        name.setWordWrap(True)
        name.setToolTip(record["source"])
        name.setTextInteractionFlags(Qt.TextSelectableByMouse)

        form.addRow("Filename:", name)

        if info:
            form.addRow(
                "Duration:",
                QLabel(format_video_duration(info["duration"])),
            )

            form.addRow(
                "Display size:",
                QLabel(
                    f"{info.get('display_width', '?')} × "
                    f"{info.get('display_height', '?')}"
                ),
            )
        else:
            error = QLabel(record.get("error", "Inspection failed."))
            error.setWordWrap(True)
            form.addRow("Status:", error)

    else:
        valid = sum(bool(record.get("info")) for record in sources)

        form.addRow(
            "Selected:",
            QLabel(f"{len(sources):,} videos"),
        )

        form.addRow(
            "Inspected:",
            QLabel(f"{valid:,}"),
        )

        form.addRow(
            "Unable to inspect:",
            QLabel(f"{len(sources) - valid:,}"),
        )


def gif_operation_fields(form, state):
    from PySide6.QtWidgets import (
        QComboBox,
        QDoubleSpinBox,
        QLabel,
        QLineEdit,
    )

    start = QLineEdit(str(state["start"]))
    start.setPlaceholderText("HH:MM:SS.sss")

    form.addRow("Start time:", start)

    duration = QDoubleSpinBox()
    duration.setRange(0.001, 15.0)
    duration.setDecimals(3)
    duration.setSingleStep(0.5)
    duration.setValue(float(state["duration"]))
    duration.setSuffix(" seconds")

    form.addRow("Duration:", duration)

    def choice(label, items, key):
        widget = QComboBox()

        for caption, value in items:
            widget.addItem(caption, value)

        index = widget.findData(str(state[key]))

        if index < 0:
            raise ValueError(f"Unsupported setting: {key}")

        widget.setCurrentIndex(index)
        form.addRow(label, widget)

        return widget

    fps = choice(
        "Frame rate:",
        [(f"{n} FPS", str(n)) for n in (10, 12, 15, 24)],
        "fps",
    )

    width = choice(
        "Maximum width:",
        [(f"{n} px", str(n)) for n in (320, 480, 640, 800)],
        "width",
    )

    loop = choice(
        "Loop:",
        [
            ("Repeat forever", "infinite"),
            ("Play once", "once"),
        ],
        "loop",
    )

    estimate = QLabel()
    estimate.setWordWrap(True)
    form.addRow(estimate)

    def read():
        values = {
            "start": start.text().strip(),
            "duration": f"{duration.value():.3f}".rstrip("0").rstrip("."),
            "fps": fps.currentData(),
            "width": width.currentData(),
            "loop": loop.currentData(),
        }

        count = math.ceil(
            duration.value() * int(fps.currentData())
        )

        estimate.setText(
            f"Approximately {count} frames per video. "
            "Audio is omitted. Maximum 360 frames."
        )

        return values

    def connect(callback):
        start.textChanged.connect(callback)
        duration.valueChanged.connect(callback)
        fps.currentIndexChanged.connect(callback)
        width.currentIndexChanged.connect(callback)
        loop.currentIndexChanged.connect(callback)

    read()

    return read, connect


def cli(arguments=None):
    import argparse
    import os
    import shutil

    from kim_video_workflow_ui import run_video_settings_review
    from PySide6.QtWidgets import QApplication

    from kim_destination import preferred_destination_from_settings

    from kim_video_workflow import (
        selected_sources,
        inspect_video_batch,
    )


    parser = argparse.ArgumentParser(
        description="KIMng animated GIF derivatives"
    )

    for key, default in GIF_DEFAULTS.items():
        parser.add_argument("--" + key, default=default)

    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("sources", nargs="+")

    args = parser.parse_args(arguments)

    graphical = bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
    )

    if not graphical:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    app = QApplication.instance() or QApplication([])

    for dependency in ("ffmpeg", "ffprobe"):
        if not shutil.which(dependency):
            raise ValueError(
                f"Required dependency missing: {dependency}"
            )

    config = {
        key: getattr(args, key)
        for key in GIF_DEFAULTS
    }

    config.update(
        mode="gif",
        format="gif",
        naming=gif_preferences(),
    )

    validate_gif_settings(config)

    sources = selected_sources(args.sources)

    destination = preferred_destination_from_settings(
        validate=False
    )

    inspected = inspect_video_batch(
        sources, contact_probe, {}, graphical
    )

    return run_video_settings_review(
        inspected, config, destination, graphical,
        action_name=ACTION_NAME,
        plan=build_gif_plan,
        populate_source=gif_source_fields,
        populate_operation=gif_operation_fields,
        columns=GIF_REVIEW_COLUMNS,
        widths=GIF_REVIEW_WIDTHS,
        describe=gif_review_values,
        render=render_gif,
    )


def main():
    import os
    os.environ.pop("KIM_PSD_CACHE", None)

    from kim_video_workflow import video_main

    return video_main(cli, 'KIMng - Animated GIF')


if __name__ == "__main__":
    raise SystemExit(main())
