"""Protected, reviewed audio derivatives of selected videos."""

import json
import math
from pathlib import Path

from kim_destination import (
    DestinationReservations,
    allocate_derivative,
    validate_shared_directory,
    verify_entry,
)
from kim_process import (
    ProcessCancelled,
    checkpoint,
    run_bounded_process,
)
from kim_settings_file import read_affix_preferences
from kim_video_process import (
    encode_with_progress,
    primary_video_stream,
    protected_video_command,
)
from kim_video_workflow import check_source

from kim_video_frames import validate_output_filename


AUDIO_FORMATS = {
    "m4a": ("aac", "ipod", "mp4"),
    "mp3": ("mp3", "mp3", "mp3"),
    "flac": ("flac", "flac", "flac"),
    "wav": ("pcm_s16le", "wav", "wav"),
}

AUDIO_ENCODERS = {
    "m4a": "aac",
    "mp3": "libmp3lame",
    "flac": "flac",
    "wav": "pcm_s16le",
}

VIDEO_CONTAINERS = {
    "mp4": "mp4",
    "m4v": "mp4",
    "mov": "mov",
    "mkv": "matroska",
    "webm": "webm",
    "avi": "avi",
    "flv": "flv",
    "wmv": "asf",
    "asf": "asf",
    "ts": "mpegts",
    "mts": "mpegts",
    "m2ts": "mpegts",
    "mpg": "mpeg",
    "mpeg": "mpeg",
    "vob": "vob",
    "3gp": "3gp",
    "3g2": "3g2",
    "ogg": "ogg",
    "ogv": "ogg",
}

CONTAINER_ALIASES = {
    "mp4": {"mov", "mp4"},
    "mov": {"mov", "mp4"},
    "3gp": {"mov", "mp4", "3gp"},
    "3g2": {"mov", "mp4", "3g2"},
    "matroska": {"matroska", "webm"},
    "webm": {"matroska", "webm"},
    "vob": {"mpeg"},
}


def positive_duration(*values):
    for value in values:
        try:
            result = float(value)
        except (TypeError, ValueError):
            continue

        if math.isfinite(result) and result > 0:
            return result

    raise ValueError("Media duration is unavailable.")


def probe_media(path, *, source=True, expected=None):
    arguments = [
        "ffprobe", "-v", "error",
        "-show_streams",
        "-show_format",
        "-show_chapters",
        "-of", "json",
        "-i", str(path),
    ]

    if source:
        result = protected_video_command(
            path, arguments, expected=expected,
        )
    else:
        result = run_bounded_process(
            arguments,
            limit=32 * 1024 * 1024,
            timeout=90,
        )

    if result.returncode:
        raise ValueError(
            result.stderr.decode(
                "utf-8", "replace"
            ).strip()
            or "Unable to inspect media streams."
        )

    data = json.loads(result.stdout)

    if not isinstance(data.get("streams"), list):
        raise ValueError("Media stream inventory is unavailable.")

    return data


def inspect_audio(source):
    """One protected source inspection for both audio operations."""
    from kim_process import identity

    before = identity(source)

    data = probe_media(
        source, expected=before
    )

    streams = data["streams"]

    video = [
        stream for stream in streams
        if stream.get("codec_type") == "video"
    ]

    audio = [
        stream for stream in streams
        if stream.get("codec_type") == "audio"
    ]

    if not video:
        raise ValueError("No video stream found.")

    container = data.get("format", {})

    duration = positive_duration(
        container.get("duration"),
        video[0].get("duration"),
    )

    if identity(source) != before:
        raise ValueError("Video changed during inspection.")

    return {
        "identity": before,
        "streams": streams,
        "video": video,
        "audio": audio,
        "chapters": data.get("chapters", []),
        "container": container,
        "duration": duration,
    }


def audio_preferences():
    preferences = read_affix_preferences({
        "KIM_AFFIX_AUDIO": "audio",
        "KIM_AFFIX_MUTED": "muted",
    })

    return {
        "position": preferences["KIM_NAME_AFFIX_POSITION"],
        "extract": preferences["KIM_AFFIX_AUDIO"],
        "mute": preferences["KIM_AFFIX_MUTED"],
    }


def output_container(source, info):
    extension = Path(source).suffix.lstrip(".")
    muxer = VIDEO_CONTAINERS.get(extension.lower())

    actual = set(
        info["container"].get(
            "format_name", ""
        ).split(",")
    )

    if muxer is not None:
        allowed = CONTAINER_ALIASES.get(
            muxer, {muxer}
        )

        if actual & allowed:
            return extension, muxer

    for token, suffix in (
        ("mp4", "mp4"),
        ("matroska", "mkv"),
        ("webm", "webm"),
        ("mov", "mov"),
        ("avi", "avi"),
        ("mpegts", "ts"),
        ("mpeg", "mpeg"),
    ):
        if token in actual:
            return suffix, VIDEO_CONTAINERS[suffix]

    raise ValueError(
        "No supported output container was identified."
    )


def _unsupported_mute_data_stream_records(info, muxer):
    """Return data stream records that FFmpeg cannot faithfully copy on mute."""
    if muxer not in ("mp4", "mov", "3gp", "3g2"):
        return []

    unsupported = []

    for stream in info["streams"]:
        if stream.get("codec_type") != "data":
            continue

        codec = (stream.get("codec_name") or "").lower()
        tag = (stream.get("codec_tag_string") or "").strip()

        if (
            not codec
            or codec == "none"
            or tag.lower() in ("djmd", "dbgi", "tmcd")
        ):
            unsupported.append(stream)

    return unsupported


def unsupported_mute_data_streams(info, muxer):
    """Identify data streams that FFmpeg cannot faithfully copy on mute."""
    return [
        (stream.get("codec_tag_string") or "").strip()
        or (stream.get("codec_name") or "").lower()
        or "unknown"
        for stream in _unsupported_mute_data_stream_records(info, muxer)
    ]


def validated_mute_omission_indices(entry):
    """Independently validate approved mute omission records against source."""
    info = entry.get("info")
    if not isinstance(info, dict) or not isinstance(info.get("streams"), list):
        raise ValueError("Source stream inventory is unavailable.")

    muxer = entry.get("muxer")
    raw_omitted = entry.get("omitted_streams", ())
    if raw_omitted is None:
        raw_omitted = ()
    if not isinstance(raw_omitted, (list, tuple)):
        raise ValueError("Invalid approved stream omission list.")

    flag = entry.get("omit_unsupported_data", False)
    if not isinstance(flag, bool):
        raise ValueError("Invalid approved stream omission flag.")

    if bool(raw_omitted) != flag:
        raise ValueError(
            "Approved stream omission flag disagrees with omission records."
        )

    allowed_streams = {
        stream.get("index"): stream
        for stream in _unsupported_mute_data_stream_records(info, muxer)
    }

    approved = []
    seen = set()

    for record in raw_omitted:
        if not isinstance(record, dict):
            raise ValueError("Invalid approved stream omission record.")
        index = record.get("index")
        if type(index) is not int or index < 0:
            raise ValueError("Invalid approved stream omission index.")
        if index in seen:
            raise ValueError(f"Duplicate approved stream omission index: {index}.")
        if index not in allowed_streams:
            raise ValueError(
                f"Unauthorized stream omission index: {index}."
            )
        source_stream = allowed_streams[index]
        if (
            record.get("codec_type") != source_stream.get("codec_type")
            or record.get("codec_name") != source_stream.get("codec_name")
            or record.get("codec_tag_string") != source_stream.get("codec_tag_string")
        ):
            raise ValueError(
                f"Approved stream omission record does not match source stream {index}."
            )
        seen.add(index)
        approved.append(index)

    if set(approved) != set(allowed_streams):
        raise ValueError(
            "Approved stream omissions do not match required unsupported source streams."
        )

    return sorted(approved)


def build_audio_plan(sources, config, destination):
    destination = validate_shared_directory(
        destination, preserve_alias=True
    )

    mode = config["mode"]

    if mode not in ("extract", "mute"):
        raise ValueError("Invalid audio operation.")

    if (
        mode == "extract"
        and config["format"] not in AUDIO_FORMATS
    ):
        raise ValueError("Unsupported audio output format.")

    preferences = config["naming"]
    reserved = DestinationReservations()
    entries = []

    custom_names = config.get("filenames", {})

    for record in sorted(
        sources,
        key=lambda item: item["source"] not in custom_names,
    ):
        checkpoint()

        entry = dict(record)

        entry.update(
            mode=mode,
            status="error",
            publication="create",
            target="",
            detail="",
        )

        entries.append(entry)

        try:
            if record.get("error"):
                raise ValueError(record["error"])

            check_source(entry)

            info = entry["info"]
            audio = info["audio"]

            if not audio:
                if mode == "mute":
                    entry.update(
                        status="skip",
                        detail=(
                            "No audio streams. "
                            "No output will be created."
                        ),
                    )
                    continue

                raise ValueError(
                    "No audio stream to extract."
                )

            omitted_streams = []
            omit_unsupported_data = False

            if mode == "extract":
                extension = config["format"]

                codec, muxer, _ = AUDIO_FORMATS[
                    extension
                ]

                encoder = AUDIO_ENCODERS[extension]

                if (
                    extension == "m4a"
                    and audio[0].get("codec_name") == "aac"
                ):
                    encoder = "copy"

                duration = positive_duration(
                    audio[0].get("duration"),
                    info["duration"],
                )

                detail = (
                    "Copy AAC without re-encoding."
                    if encoder == "copy"
                    else f"Encode audio as {codec}."
                )

                if len(audio) > 1:
                    detail += (
                        f" Export the first of "
                        f"{len(audio)} audio streams; "
                        "additional streams are omitted."
                    )
            else:
                extension, muxer = output_container(
                    entry["source"], info
                )

                omitted_streams = _unsupported_mute_data_stream_records(
                    info, muxer
                )
                omit_unsupported_data = bool(omitted_streams)

                primary = primary_video_stream(info)
                codec = (
                    primary.get("codec_name", "Unknown")
                    if primary is not None
                    else "Unknown"
                )

                encoder = "copy"
                duration = info["duration"]

                detail = (
                    (
                        "Remove 1 audio stream."
                        if len(audio) == 1
                        else f"Remove all {len(audio)} audio streams."
                    )
                    + (
                        " Copy compatible video without re-encoding."
                        if omit_unsupported_data
                        else " Copy remaining streams without re-encoding."
                    )
                )

                warning = ""
                if omitted_streams:
                    from kim_video_process import (
                        omitted_stream_labels,
                        video_omission_warning,
                    )

                    kinds = omitted_stream_labels(omitted_streams)
                    detail += (
                        f" Omitted auxiliary streams: {kinds}."
                    )
                    retained_pics = [
                        stream for stream in info.get("video", ())
                        if stream.get("disposition", {}).get("attached_pic")
                    ]
                    if retained_pics:
                        detail += (
                            f" Retained attached picture(s): {len(retained_pics)}."
                        )
                    warning = video_omission_warning(
                        [{"status": "change", "omitted_streams": omitted_streams}],
                        video_copied=True,
                    )

            stem = Path(entry["source"]).stem
            tag = preferences[mode]

            seed = (
                f"{tag}-{stem}"
                if preferences["position"] == "prefix"
                else f"{stem}-{tag}"
            ) + "." + extension

            custom = config.get(
                "filenames", {}
            ).get(entry["source"])

            if custom is not None:
                validate_output_filename(
                    custom, extension
                )
                seed = custom

            target, snapshot = allocate_derivative(
                entry["source"],
                seed,
                destination,
                reserved,
                collision_policy=(
                    "block" if custom is not None
                    else "number"
                ),
            )

            entry.update(
                status="change",
                target=str(target),
                destination=snapshot,
                entry=None,
                format=extension,
                muxer=muxer,
                codec=codec,
                encoder=encoder,
                duration=duration,
                omitted_streams=omitted_streams,
                omit_unsupported_data=omit_unsupported_data,
                warning=warning if mode == "mute" else "",
                detail=detail,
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

    by_source = {
        entry["source"]: entry for entry in entries
    }

    return [
        by_source[record["source"]]
        for record in sources
    ]


def stream_signature(stream):
    """Characteristics that stream-copy output must preserve."""
    return tuple(
        stream.get(key)
        for key in (
            "codec_type",
            "codec_name",
            "width",
            "height",
        )
    )


def verify_audio_output(entry, output, progress):
    data = probe_media(output, source=False)
    streams = data["streams"]

    actual_formats = set(
        data.get("format", {}).get(
            "format_name", ""
        ).split(",")
    )

    expected_duration = entry["duration"]

    if entry["mode"] == "extract":
        codec, _, container = AUDIO_FORMATS[
            entry["format"]
        ]

        if (
            len(streams) != 1
            or streams[0].get("codec_type") != "audio"
            or streams[0].get("codec_name") != codec
            or container not in actual_formats
        ):
            raise ValueError(
                "Unexpected extracted audio format or streams."
            )

        duration = positive_duration(
            streams[0].get("duration"),
            data.get("format", {}).get("duration"),
        )

        lower = min(
            0.1, max(0.03, expected_duration * 0.02)
        )

        upper = (
            0.25
            if entry["format"] in ("m4a", "mp3")
            else 0.1
        )

        if not (
            -lower <= duration - expected_duration <= upper
        ):
            raise ValueError(
                "Extracted audio duration differs "
                "from the selected audio stream."
            )

        maps = ["-map", "0:a:0"]

    else:
        if any(stream.get("codec_type") == "audio" for stream in streams):
            raise ValueError(
                "Muted output still contains an audio stream."
            )

        omitted_indices = set(validated_mute_omission_indices(entry))

        expected = [
            stream_signature(stream)
            for stream in entry["info"]["streams"]
            if (
                stream.get("codec_type") != "audio"
                and stream.get("index") not in omitted_indices
            )
        ]

        actual = [
            stream_signature(stream)
            for stream in streams
        ]

        if actual != expected:
            raise ValueError(
                "Muted output changed or omitted "
                "a non-audio stream."
            )

        allowed = CONTAINER_ALIASES.get(
            entry["muxer"], {entry["muxer"]}
        )

        if not actual_formats & allowed:
            raise ValueError(
                "Unexpected muted video container."
            )

        for original, copied in zip(
            entry["info"]["video"],
            [
                stream for stream in streams
                if stream.get("codec_type") == "video"
            ],
        ):
            for field in (
                "pix_fmt",
                "color_range",
                "color_space",
                "color_transfer",
                "color_primaries",
                "chroma_location",
            ):
                orig_val = original.get(field)
                if orig_val not in (None, "", "unknown", "unspecified"):
                    if copied.get(field) != orig_val:
                        raise ValueError(
                            f"Video {field.replace('_', ' ')} changed "
                            f"during remuxing: expected {orig_val}, "
                            f"received {copied.get(field)}."
                        )

            original_count = original.get("nb_frames")
            copied_count = copied.get("nb_frames")

            if (
                original_count not in (None, "N/A")
                and copied_count not in (None, "N/A")
                and original_count != copied_count
            ):
                raise ValueError(
                    "Video frame count changed during remuxing."
                )

            original_duration = positive_duration(
                original.get("duration"),
                expected_duration,
            )

            copied_duration = positive_duration(
                copied.get("duration"),
                data.get("format", {}).get("duration"),
            )

            if abs(
                original_duration - copied_duration
            ) >= 0.1:
                raise ValueError(
                    "Video stream duration changed during remuxing."
                )

        if len(data.get("chapters", [])) != len(
            entry["info"]["chapters"]
        ):
            raise ValueError(
                "Chapter inventory changed during remuxing."
            )

        maps = ["-map", "0:v"]

    checkpoint()

    progress("Decoding output for validation")

    result = run_bounded_process(
        [
            "ffmpeg", "-hide_banner", "-v", "error",
            "-xerror", "-nostdin",
            "-i", str(output),
            *maps,
            "-f", "null", "-",
        ],
        limit=8 * 1024 * 1024,
        timeout=1800,
    )

    if result.returncode:
        raise ValueError(
            result.stderr.decode(
                "utf-8", "replace"
            ).strip()
            or "Output decoding failed."
        )


def render_audio(
    entry, config, output, cancelled, progress,
):
    """Render and validate within the shared private stage."""
    checkpoint()

    arguments = [
        "ffmpeg", "-hide_banner", "-v", "error",
        "-nostdin", "-n",
        "-i", entry["source"],
    ]

    if entry["mode"] == "extract":
        progress(
            "Copying AAC audio"
            if entry["encoder"] == "copy"
            else "Encoding extracted audio"
        )

        arguments += [
            "-map", "0:a:0",
            "-vn", "-sn", "-dn",
            "-c:a", entry["encoder"],
        ]

        if entry["format"] == "mp3":
            arguments += ["-q:a", "2"]

        if (
            entry["format"] == "m4a"
            and entry["encoder"] != "copy"
        ):
            arguments += ["-b:a", "192k"]
    else:
        progress("Copying video without audio")

        omitted_indices = validated_mute_omission_indices(entry)
        arguments += [
            "-map", "0",
            "-map", "-0:a",
        ]
        for index in omitted_indices:
            arguments += ["-map", f"-0:{index}"]
        arguments += [
            "-map_metadata", "0",
            "-map_chapters", "0",
            "-c", "copy",
        ]
        if omitted_indices and entry["muxer"] == "mp4":
            arguments += [
                "-write_tmcd", "0",
                "-movflags", "+faststart+write_colr",
            ]

    arguments += [
        "-f", entry["muxer"], str(output)
    ]

    result = encode_with_progress(
        entry["source"],
        arguments,
        expected=entry["identity"],
        output=output,
        duration=entry["duration"],
        progress=progress,
        timeout=1800,
    )

    if result.returncode:
        raise ValueError(
            result.stderr.decode(
                "utf-8", "replace"
            ).strip()
            or "Audio processing failed."
        )

    checkpoint()

    progress("Inspecting encoded output")

    verify_audio_output(entry, output, progress)


ACTION_NAMES = {
    "extract": "Extract Video Audio",
    "mute": "Remove Audio from Video",
}


def audio_source_fields(source_layout, sources):
    from kim_video_workflow_ui import format_video_duration

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    single = len(sources) == 1

    if single:
        record = sources[0]
        info = record.get("info", {})

        filename = QLabel(
            Path(record["source"]).name
        )

        filename.setTextFormat(Qt.PlainText)
        filename.setWordWrap(True)
        filename.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        filename.setToolTip(record["source"])

        source_layout.addRow("Filename:", filename)

        if info:
            source_layout.addRow(
                "Duration:",
                QLabel(format_video_duration(info["duration"])),
            )

            primary = primary_video_stream(info)
            video_codecs = (
                primary.get("codec_name", "Unknown").upper()
                if primary is not None
                else "Unknown"
            )

            audio_codecs = ", ".join(
                stream.get("codec_name", "Unknown").upper()
                for stream in info["audio"]
            )

            source_layout.addRow(
                "Video codec:", QLabel(video_codecs)
            )

            source_layout.addRow(
                "Audio streams:",
                QLabel(
                    f"{len(info['audio'])} "
                    + (f"({audio_codecs})" if audio_codecs else "")
                ),
            )

        elif record.get("error"):
            error = QLabel(record["error"])
            error.setWordWrap(True)
            source_layout.addRow("Status:", error)

    else:
        inspected = [
            record for record in sources
            if record.get("info")
        ]

        audio_count = sum(
            bool(record["info"]["audio"])
            for record in inspected
        )

        source_layout.addRow(
            "Selected:", QLabel(f"{len(sources):,} videos")
        )

        source_layout.addRow(
            "With audio:", QLabel(f"{audio_count:,}")
        )

        source_layout.addRow(
            "Without audio:",
            QLabel(f"{len(inspected) - audio_count:,}"),
        )

        source_layout.addRow(
            "Unable to inspect:",
            QLabel(f"{len(sources) - len(inspected):,}"),
        )


def audio_operation_fields(operation_layout, state):
    from PySide6.QtWidgets import QComboBox, QLabel

    mode = state["mode"]

    choice = None

    if mode == "extract":
        choice = QComboBox()

        for label, value in (
            ("M4A (AAC)", "m4a"),
            ("MP3", "mp3"),
            ("FLAC", "flac"),
            ("WAV", "wav"),
        ):
            choice.addItem(label, value)

        choice.setCurrentIndex(
            choice.findData(state["format"])
        )

        operation_layout.addRow(
            "Audio format:", choice
        )

    else:
        operation_layout.addRow(
            "Audio:", QLabel("Remove all audio streams")
        )

        operation_layout.addRow(
            "Video:", QLabel("Copy without re-encoding")
        )

    explanation = QLabel()
    explanation.setWordWrap(True)
    operation_layout.addRow(explanation)

    def read():
        fmt = (
            choice.currentData()
            if choice is not None
            else state["format"]
        )

        if mode == "extract":
            explanation.setText(
                {
                    "m4a": (
                        "Compatible AAC is copied without "
                        "re-encoding. Other audio is encoded as AAC."
                    ),
                    "mp3": "Encode compressed MP3 audio.",
                    "flac": "Encode lossless FLAC audio.",
                    "wav": "Encode uncompressed PCM audio.",
                }[fmt]
                + " Only the first audio stream is exported."
            )
        else:
            explanation.setText(
                "Already-silent videos are skipped."
            )

        return {"format": fmt}

    def connect(callback):
        if choice is not None:
            choice.currentIndexChanged.connect(callback)

    read()

    return read, connect


def audio_review_values(entry, config):
    info = entry.get("info", {})
    target = entry.get("target")
    status = entry["status"]

    audio_count = len(info.get("audio", [])) if info else 0
    if info:
        audio_text = (
            f"{audio_count} → 0"
            if config["mode"] == "mute" and status == "change"
            else str(audio_count)
        )
    else:
        audio_text = ""

    if status == "change":
        if config["mode"] == "mute":
            action = "Remove audio"
        elif entry.get("encoder") == "copy":
            action = "Copy audio"
        else:
            action = "Encode audio"
    else:
        action = ""

    return (
        Path(entry["source"]).name,
        audio_text,
        entry.get("codec", "").upper(),
        Path(target).name if target else "",
        str(Path(target).parent) if target else "",
        action,
        {
            "change": "Ready",
            "error": "Blocked",
            "skip": "Skipped",
        }.get(status, status),
    )


AUDIO_REVIEW_COLUMNS = (
    "Source video",
    "Audio streams",
    "Codec",
    "Output filename",
    "Destination",
    "Action",
    "Status",
)

AUDIO_REVIEW_WIDTHS = (
    220, 105, 75, 240, 195, 115, 75,
)


def cli(arguments=None):
    import argparse

    from kim_video_workflow_ui import run_video_settings_review

    from kim_destination import (
        preferred_destination_from_settings,
    )
    from kim_video_workflow import (
        selected_sources,
        inspect_video_batch,
        parse_video_launcher_arguments,
    )

    parser = argparse.ArgumentParser(
        description="KIMng video audio derivatives"
    )

    parser.add_argument(
        "--mode",
        required=True,
        choices=("extract", "mute"),
    )

    parser.add_argument(
        "--format",
        choices=tuple(AUDIO_FORMATS),
        default="m4a",
    )

    parser.add_argument(
        "--interactive",
        action="store_true",
    )

    args, graphical, app = parse_video_launcher_arguments(
        parser, arguments,
    )

    sources = selected_sources(args.sources)

    config = {
        "mode": args.mode,
        "format": args.format,
        "naming": audio_preferences(),
        "interactive": args.interactive,
    }

    destination = preferred_destination_from_settings(
        validate=False
    )

    inspected = inspect_video_batch(
        sources,
        inspect_audio,
        {},
        graphical,
    )

    return run_video_settings_review(
        inspected, config, destination, graphical,
        action_name=ACTION_NAMES[args.mode],
        plan=build_audio_plan,
        populate_source=audio_source_fields,
        populate_operation=audio_operation_fields,
        columns=AUDIO_REVIEW_COLUMNS,
        widths=AUDIO_REVIEW_WIDTHS,
        describe=audio_review_values,
        render=render_audio,
    )


def main():
    from kim_video_workflow import video_main

    return video_main(cli, 'KIMng - Video Audio')


if __name__ == "__main__":
    raise SystemExit(main())
