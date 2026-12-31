"""Protected, create-only video conversion derivatives."""

from fractions import Fraction
import math
from pathlib import Path
import re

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

from kim_video_audio import (
    inspect_audio,
    probe_media,
    positive_duration,
    VIDEO_CONTAINERS,
    CONTAINER_ALIASES,
)

from kim_video_frames import validate_output_filename
from kim_video_process import (
    encode_with_progress,
    ffmpeg_video_encoders as encoder_capabilities,
    ffmpeg_encoder_pixel_formats,
    protected_video_command,
)
from kim_video_workflow import check_source


ACTION_NAME = "Convert Video"

RESOLUTIONS = {
    "hd720": (1280, 720),
    "hd1080": (1920, 1080),
}

CODECS = {
    "libx264": "h264",
    "libx265": "hevc",
    "av1": "av1",
}

CODEC_NAMES = {
    "libx264": "H.264",
    "libx265": "H.265",
    "av1": "AV1",
}

AV1_QUALITIES = {
    "high": (28, 6),
    "balanced": (35, 8),
    "smallest": (42, 8),
}


def integer_option(value, minimum, maximum, label):
    raw = str(value)

    if not re.fullmatch(r"-?[0-9]+", raw):
        raise ValueError(f"Invalid {label}.")

    number = int(raw)

    if not minimum <= number <= maximum:
        raise ValueError(
            f"{label} must be between "
            f"{minimum} and {maximum}."
        )

    return number


def resolve_settings(config, capabilities):
    codec = config["codec"]
    size = config["size"]
    container = config["container"]

    if codec not in CODECS:
        raise ValueError("Unsupported video codec.")

    if size not in RESOLUTIONS:
        raise ValueError(
            "Video size must be hd720 or hd1080."
        )

    if container not in ("orig", "mp4"):
        raise ValueError(
            "Video container must be original or MP4."
        )

    speed = None

    if codec == "av1":
        if config.get("crf") not in (None, ""):
            raise ValueError(
                "AV1 uses AV1 quality settings."
            )

        encoder = next(
            (
                name for name in (
                    "libsvtav1", "libaom-av1",
                )
                if name in capabilities
            ),
            None,
        )

        if encoder is None:
            raise ValueError(
                "No supported AV1 encoder is available."
            )

        quality = config.get("av1_quality")

        if quality == "custom":
            crf = integer_option(
                config.get("custom_crf", 30),
                0, 63, "AV1 CRF",
            )

            low, high = (
                (-2, 13)
                if encoder == "libsvtav1"
                else (0, 8)
            )

            speed = integer_option(
                config.get("custom_speed", 7),
                low, high, "AV1 speed",
            )

        elif quality in AV1_QUALITIES:
            crf, speed = AV1_QUALITIES[quality]

        else:
            raise ValueError(
                "Select an AV1 quality preset."
            )

    else:
        encoder = codec

        if encoder not in capabilities:
            raise ValueError(
                f"Required encoder unavailable: {encoder}"
            )

        if config.get("av1_quality") not in (None, ""):
            raise ValueError(
                "AV1 quality requires the AV1 codec."
            )

        if str(config.get("crf")) not in (
            "17", "23", "29",
        ):
            raise ValueError(
                "Video CRF must be 17, 23 or 29."
            )

        crf = int(config["crf"])

    return {
        "codec": codec,
        "encoder": encoder,
        "crf": crf,
        "speed": speed,
        "container": container,
        "limit": RESOLUTIONS[size],
    }


_DOVI_CODEC_TAGS = frozenset({"dvhe", "dvh1", "dvav", "dva1", "dav1"})
_HDR10PLUS_SIDE_DATA = "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"
_DOVI_CONFIG_SIDE_DATA = "DOVI configuration record"
_DOVI_FRAME_SIDE_DATA = frozenset({"Dolby Vision RPU Data", "Dolby Vision Metadata"})


def _stream_dolby_vision_profile(video):
    for item in video.get("side_data_list") or ():
        if item.get("side_data_type") == _DOVI_CONFIG_SIDE_DATA:
            profile = item.get("dv_profile")
            return int(profile) if profile is not None else -1
    if str(video.get("codec_tag_string") or "").lower() in _DOVI_CODEC_TAGS:
        return -1
    return None


def dynamic_hdr_warning(video):
    """Disclose dynamic HDR preservation limits without reopening sources."""
    profile = _stream_dolby_vision_profile(video)

    if profile is not None:
        label = (
            f"Dolby Vision Profile {profile}"
            if profile >= 0 else "Dolby Vision"
        )
        warning = (
            f"{label}: Dynamic Dolby Vision metadata "
            "will not be preserved."
        )
        if profile == 5:
            warning += (
                " Correct conversion of the proprietary color "
                "representation has not been qualified."
            )
        return warning

    side_data = {
        item.get("side_data_type")
        for item in video.get("side_data_list") or ()
    }

    if _HDR10PLUS_SIDE_DATA in side_data:
        return "HDR10+ dynamic metadata will not be preserved."

    if _DOVI_FRAME_SIDE_DATA.intersection(side_data):
        return "Dynamic Dolby Vision metadata will not be preserved."

    if video.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        return (
            "Dynamic HDR metadata, if present, may not be preserved. "
            "Dynamic metadata throughout the source has not been verified."
        )

    return ""


def resolve_source_representation(video, settings, config, formats):
    """Select an encoder without reducing the source pixel format."""
    pixel_format = video.get("pix_fmt")

    if not pixel_format or pixel_format in ("unknown", "none"):
        raise ValueError("Source pixel format is unavailable.")

    selected = dict(settings)

    if selected["codec"] == "av1":
        candidates = ("libsvtav1", "libaom-av1")
    else:
        candidates = (selected["encoder"],)

    compatible = [
        encoder for encoder in candidates
        if pixel_format in formats.get(encoder, ())
    ]

    if not compatible:
        raise ValueError(
            f"No available encoder can preserve {pixel_format}. "
            "Choose another codec."
        )

    encoder = compatible[0]

    if (
        selected["codec"] == "av1"
        and config.get("av1_quality") == "custom"
    ):
        low, high = (
            (-2, 13) if encoder == "libsvtav1" else (0, 8)
        )

        selected["speed"] = integer_option(
            selected["speed"],
            low,
            high,
            f"AV1 speed for {encoder}",
        )

    selected["encoder"] = encoder
    selected["pixel_format"] = pixel_format

    color = {}

    for key in (
        "color_range",
        "color_space",
        "color_transfer",
        "color_primaries",
        "chroma_location",
    ):
        value = video.get(key)

        if value not in (None, "", "unknown", "unspecified"):
            color[key] = value

    selected["color"] = color

    # Qualified AOM conversions may omit the left chroma-location
    # designation despite preserving the complete pixel format.
    selected["optional_chroma_location"] = (
        encoder == "libaom-av1"
        and color.get("chroma_location") == "left"
        and pixel_format in (
            "yuv420p", "yuv420p10le",
        )
    )

    return selected


def video_rotation(stream):
    values = [
        side["rotation"]
        for side in stream.get("side_data_list", [])
        if "rotation" in side
    ]

    if not values:
        raw = stream.get("tags", {}).get("rotate", 0)
    else:
        raw = values[0]

    rotation = float(raw)

    if not math.isfinite(rotation):
        raise ValueError("Invalid video rotation.")

    quarter = round(rotation / 90)

    if abs(rotation - quarter * 90) > 0.01:
        raise ValueError(
            "Unsupported non-orthogonal video rotation."
        )

    return quarter % 4


def aspect_ratio(stream):
    raw = stream.get("display_aspect_ratio")

    if isinstance(raw, str):
        try:
            ratio = Fraction(raw.replace(":", "/"))

            if ratio > 0:
                return ratio

        except (ValueError, ZeroDivisionError):
            pass

    return Fraction(
        stream["width"], stream["height"]
    )


def conversion_geometry(stream, limit):
    width = int(stream["width"])
    height = int(stream["height"])

    if width < 1 or height < 1:
        raise ValueError("Invalid source geometry.")

    rotation = video_rotation(stream)
    dar = aspect_ratio(stream)

    if rotation % 2:
        width, height = height, width
        dar = 1 / dar

    max_width, max_height = limit

    scale = min(
        Fraction(1),
        Fraction(max_width, width),
        Fraction(max_height, height),
    )

    output_width = 2 * int(width * scale / 2)
    output_height = 2 * int(height * scale / 2)

    if output_width < 2 or output_height < 2:
        raise ValueError(
            "Source is too small for even-dimension encoding."
        )

    return {
        "original": (width, height),
        "output": (output_width, output_height),
        "dar": dar,
        "rotation": rotation,
    }


def conversion_container(source, info, settings):
    if settings["container"] == "mp4":
        return "mp4", "mp4"

    extension = Path(source).suffix.lower().lstrip(".")

    muxer = VIDEO_CONTAINERS.get(extension)

    if extension == "vob":
        muxer = "mpeg"

    if extension == "3g2":
        muxer = "3gp"

    if muxer is None:
        raise ValueError(
            "The original container cannot be identified "
            "safely from the filename. Choose MP4."
        )

    actual = set(
        info["container"].get(
            "format_name", ""
        ).split(",")
    )

    allowed = CONTAINER_ALIASES.get(
        muxer, {muxer}
    )

    if not actual & allowed:
        raise ValueError(
            "Filename extension and detected video "
            "container disagree. Choose MP4."
        )

    if (
        muxer == "ogg"
        or (
            muxer == "webm"
            and settings["codec"] != "av1"
        )
        or (
            muxer == "mov"
            and settings["codec"] == "av1"
        )
    ):
        raise ValueError(
            "The selected codec is incompatible with "
            "the original container. Choose MP4."
        )

    return extension, muxer


def conversion_preferences():
    preferences = read_affix_preferences({
        "KIM_AFFIX_TRANSCODED": "transcoded",
    })

    return {
        "position": preferences[
            "KIM_NAME_AFFIX_POSITION"
        ],
        "affix": preferences[
            "KIM_AFFIX_TRANSCODED"
        ],
    }


def build_conversion_plan(sources, config, destination):
    destination = validate_shared_directory(
        destination, preserve_alias=True
    )

    settings = resolve_settings(
        config, config["capabilities"]
    )

    naming = config["naming"]
    names = config.get("filenames", {})

    candidates = (
        ("libsvtav1", "libaom-av1")
        if settings["codec"] == "av1"
        else (settings["encoder"],)
    )

    formats = {
        encoder: ffmpeg_encoder_pixel_formats(encoder)
        for encoder in candidates
        if encoder in config["capabilities"]
    }

    reserved = DestinationReservations()
    entries = {}

    for record in sorted(
        sources,
        key=lambda item: item["source"] not in names,
    ):
        checkpoint()

        entry = dict(record)

        entry.update(
            status="error",
            mode="convert",
            publication="create",
            target="",
            detail="",
        )

        entries[entry["source"]] = entry

        try:
            if record.get("error"):
                raise ValueError(record["error"])

            check_source(entry)

            info = entry["info"]
            video = info["video"][0]

            hdr_warning = dynamic_hdr_warning(video)
            if _stream_dolby_vision_profile(video) == 5:
                raise ValueError(
                    "Dolby Vision Profile 5 color conversion "
                    "has not been qualified."
                )

            source_settings = resolve_source_representation(
                video, settings, config, formats
            )

            geometry = conversion_geometry(
                video, settings["limit"]
            )

            extension, muxer = conversion_container(
                entry["source"], info, settings
            )

            # Preserve the established first-video/all-audio
            # conversion mapping, with explicit disclosure of
            # other streams that the derivative will omit.

            omitted = [
                stream
                for stream in info["streams"]
                if (
                    stream.get("codec_type") != "audio"
                    and stream.get("index") != video.get("index")
                )
            ]

            detail = (
                f"Encode {CODEC_NAMES[settings['codec']]} "
                f"at CRF {settings['crf']}. "
                f"Copy {len(info['audio'])} audio "
                + (
                    "stream."
                    if len(info["audio"]) == 1
                    else "streams."
                )
            )

            if settings["speed"] is not None:
                detail += (
                    f" Encoder speed: {settings['speed']}."
                )

            detail += (
                f" Encoder: {source_settings['encoder']}."
                f" Preserve pixel format: "
                f"{source_settings['pixel_format']}."
            )

            if source_settings["optional_chroma_location"]:
                detail += (
                    " Warning: The left chroma-location designation "
                    "may not be retained by this AV1 encoder."
                )

            warning = hdr_warning
            if omitted:
                from kim_video_process import (
                    omitted_stream_labels,
                    video_omission_warning,
                )

                kinds = omitted_stream_labels(omitted)

                detail += (
                    f" Omitted auxiliary streams: {kinds}."
                )
                omission_warning = video_omission_warning(
                    [{"status": "change", "omitted_streams": omitted}],
                    video_copied=False,
                )
                warning = "\n".join(
                    dict.fromkeys(
                        value for value in (warning, omission_warning)
                        if value
                    )
                )

            stem = Path(entry["source"]).stem
            affix = naming["affix"]

            seed = (
                f"{affix}-{stem}"
                if naming["position"] == "prefix"
                else f"{stem}-{affix}"
            ) + "." + extension

            custom = names.get(entry["source"])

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
                format=extension,
                muxer=muxer,
                settings=source_settings,
                geometry=geometry,
                duration=info["duration"],
                omitted_streams=omitted,
                warning=warning,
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

    return [
        entries[record["source"]]
        for record in sources
    ]


def verify_conversion(entry, output, progress):
    settings = entry["settings"]
    info = entry["info"]

    progress("Inspecting converted video")

    data = probe_media(output, source=False)

    streams = data["streams"]

    videos = [
        stream for stream in streams
        if stream.get("codec_type") == "video"
    ]

    audio = [
        stream for stream in streams
        if stream.get("codec_type") == "audio"
    ]

    if (
        len(videos) != 1
        or len(audio) != len(info["audio"])
        or len(streams) != len(videos) + len(audio)
    ):
        raise ValueError(
            "Converted video has an unexpected stream inventory."
        )

    video = videos[0]

    if video.get("codec_name") != CODECS[settings["codec"]]:
        raise ValueError(
            "Converted video has the wrong codec."
        )

    if video.get("pix_fmt") != settings["pixel_format"]:
        raise ValueError(
            "Output pixel format differs from review: "
            f"expected {settings['pixel_format']}, "
            f"received {video.get('pix_fmt', 'unknown')}."
        )

    for field, expected in settings["color"].items():
        actual = video.get(field)

        if actual == expected:
            continue

        if (
            field == "chroma_location"
            and settings["optional_chroma_location"]
            and actual in (None, "", "unknown", "unspecified")
        ):
            continue

        raise ValueError(
            f"Output {field.replace('_', ' ')} differs from review: "
            f"expected {expected}, received {actual}."
        )

    expected_audio = [
        stream.get("codec_name")
        for stream in info["audio"]
    ]

    actual_audio = [
        stream.get("codec_name")
        for stream in audio
    ]

    if actual_audio != expected_audio:
        raise ValueError(
            "Copied audio stream codecs changed."
        )

    actual_formats = set(
        data.get("format", {}).get(
            "format_name", ""
        ).split(",")
    )

    expected_formats = CONTAINER_ALIASES.get(
        entry["muxer"],
        {entry["muxer"]},
    )

    if not actual_formats & expected_formats:
        raise ValueError(
            "Unexpected output video container."
        )

    geometry = entry["geometry"]

    actual = (
        video.get("width"),
        video.get("height"),
    )

    if actual != geometry["output"]:
        raise ValueError(
            "Output dimensions differ from review."
        )

    if video_rotation(video) != 0:
        raise ValueError(
            "Unexpected output display rotation."
        )

    expected_dar = geometry["dar"]
    actual_dar = aspect_ratio(video)

    if (
        abs(expected_dar - actual_dar)
        > expected_dar * Fraction(25, 1000)
    ):
        raise ValueError(
            "Converted display aspect ratio changed."
        )

    original = info["video"][0]

    original_count = original.get("nb_frames")
    actual_count = video.get("nb_frames")

    if (
        str(original_count).isdigit()
        and str(actual_count).isdigit()
        and int(original_count) > 0
        and int(original_count) != int(actual_count)
    ):
        raise ValueError(
            "Video frame count changed."
        )

    duration = positive_duration(
        data.get("format", {}).get("duration"),
        video.get("duration"),
    )

    expected_duration = entry["duration"]

    if (
        abs(duration - expected_duration)
        > max(0.125, expected_duration * 0.02)
    ):
        raise ValueError(
            "Converted video duration changed."
        )

    if len(data.get("chapters", [])) != len(info["chapters"]):
        raise ValueError(
            "Chapter inventory changed during conversion."
        )

    checkpoint()

    progress("Decoding converted video and audio")

    result = run_bounded_process(
        [
            "ffmpeg", "-hide_banner", "-v", "error",
            "-xerror", "-nostdin",
            "-i", str(output),
            "-map", "0:v:0",
            "-map", "0:a?",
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
            or "Converted video failed complete decoding."
        )


def render_conversion(entry, config, output, cancelled, progress):
    checkpoint()

    settings = entry["settings"]
    width, height = entry["geometry"]["output"]

    # Bind FFmpeg to the exact dimensions in the approved
    # plan. Scale preserves display aspect using sample
    # aspect ratio adjustment where necessary.

    vf_filters = [f"scale={width}:{height}"]
    setparams_map = {
        "color_range": "range",
        "color_space": "colorspace",
        "color_transfer": "color_trc",
        "color_primaries": "color_primaries",
    }
    setparams = [
        f"{setparams_map[field]}={value}"
        for field, value in settings["color"].items()
        if field in setparams_map
    ]
    if setparams:
        vf_filters.append("setparams=" + ":".join(setparams))

    arguments = [
        "ffmpeg", "-hide_banner", "-v", "error",
        "-nostdin", "-n",
        "-i", entry["source"],
        "-map", "0:v:0",
        "-map", "0:a?",
        "-map_metadata", "0",
        "-map_chapters", "0",
        "-vf", ",".join(vf_filters),
        "-fps_mode", "passthrough",
        "-c:v", settings["encoder"],
        "-crf", str(settings["crf"]),
        "-pix_fmt", settings["pixel_format"],
    ]

    color_options = {
        "color_range": "-color_range",
        "color_space": "-colorspace",
        "color_transfer": "-color_trc",
        "color_primaries": "-color_primaries",
        "chroma_location": "-chroma_sample_location",
    }

    for field, value in settings["color"].items():
        arguments += [color_options[field], value]

    if settings["codec"] == "av1":

        if settings["encoder"] == "libsvtav1":
            arguments += [
                "-preset", str(settings["speed"]),
            ]
        else:
            arguments += [
                "-b:v", "0",
                "-cpu-used", str(settings["speed"]),
            ]

    arguments += ["-c:a", "copy"]

    if entry["muxer"] == "mp4":
        arguments += ["-write_tmcd", "0", "-movflags", "+faststart+write_colr"]

    arguments += [
        "-f", entry["muxer"],
        str(output),
    ]

    progress(
        f"Encoding {CODEC_NAMES[settings['codec']]} "
        f"at {width} × {height}, CRF {settings['crf']}"
    )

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
            or "Video conversion failed."
        )

    checkpoint()

    verify_conversion(entry, output, progress)



CONVERSION_COLUMNS = (
    "Source video",
    "Original size",
    "Output size",
    "Codec",
    "Audio streams",
    "Output filename",
    "Destination",
    "Status",
)

CONVERSION_WIDTHS = (
    215, 110, 110, 110, 125, 250, 210, 85,
)


def conversion_review_values(entry, config):
    geometry = entry.get("geometry", {})
    settings = entry.get("settings", {})
    info = entry.get("info", {})
    target = entry.get("target")

    def dimensions(key):
        value = geometry.get(key)

        return (
            f"{value[0]}x{value[1]}"
            if value else ""
        )

    return (
        Path(entry["source"]).name,
        dimensions("original"),
        dimensions("output"),
        (
            "AV1 (AOM)"
            if settings.get("encoder") == "libaom-av1"
            else "AV1 (SVT)"
            if settings.get("encoder") == "libsvtav1"
            else CODEC_NAMES.get(settings.get("codec"), "")
        ),
        (
            f"{len(info['audio'])} copied"
            if info else ""
        ),
        Path(target).name if target else "",
        str(Path(target).parent) if target else "",
        {
            "change": "Ready",
            "error": "Blocked",
            "skip": "Skipped",
        }.get(entry["status"], entry["status"]),
    )


def conversion_source_fields(form, sources):
    from kim_video_workflow_ui import format_video_duration

    from PySide6.QtWidgets import QLabel
    from PySide6.QtCore import Qt

    if len(sources) == 1:
        record = sources[0]

        filename = QLabel(Path(record["source"]).name)
        filename.setTextFormat(Qt.PlainText)
        filename.setWordWrap(True)
        filename.setToolTip(record["source"])
        filename.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )

        form.addRow("Filename:", filename)

        info = record.get("info")

        if info:
            video = info["video"][0]

            display_width = video.get("width", "?")
            display_height = video.get("height", "?")

            try:
                if video_rotation(video) % 2:
                    display_width, display_height = (
                        display_height, display_width
                    )
            except (TypeError, ValueError):
                pass


            form.addRow(
                "Dimensions:",
                QLabel(
                    f"{display_width} × {display_height}"
                ),
            )

            form.addRow(
                "Video codec:",
                QLabel(video.get("codec_name", "Unknown").upper()),
            )

            form.addRow(
                "Audio streams:",
                QLabel(str(len(info["audio"]))),
            )

            form.addRow(
                "Duration:",
                QLabel(format_video_duration(info["duration"])),
            )
        else:
            error = QLabel(record.get("error", "Inspection failed."))
            error.setWordWrap(True)
            form.addRow("Status:", error)

    else:
        count = sum(bool(record.get("info")) for record in sources)

        form.addRow(
            "Selected:",
            QLabel(f"{len(sources):,} videos"),
        )

        form.addRow("Inspected:", QLabel(f"{count:,}"))

        form.addRow(
            "Unable to inspect:",
            QLabel(f"{len(sources) - count:,}"),
        )


def conversion_operation_fields(form, state):
    from PySide6.QtWidgets import (
        QComboBox,
        QLabel,
        QSpinBox,
    )

    def choice(label, items, current):
        widget = QComboBox()

        for caption, value in items:
            widget.addItem(caption, value)

        index = widget.findData(current)

        if index >= 0:
            widget.setCurrentIndex(index)

        form.addRow(label, widget)
        return widget

    available = state["capabilities"]

    codecs = [
        (label, key)
        for key, label in CODEC_NAMES.items()
        if (
            key in available
            or (
                key == "av1"
                and available & {"libsvtav1", "libaom-av1"}
            )
        )
    ]

    codec = choice("Video codec:", codecs, state["codec"])

    size = choice(
        "Maximum resolution:",
        [
            ("720p (HD)", "hd720"),
            ("1080p (Full HD)", "hd1080"),
        ],
        state["size"],
    )

    quality = choice(
        "Quality:",
        [
            ("High (CRF 17)", "17"),
            ("Balanced (CRF 23)", "23"),
            ("Smallest (CRF 29)", "29"),
        ],
        str(state.get("crf") or "23"),
    )

    av1 = choice(
        "AV1 quality:",
        [
            ("High", "high"),
            ("Balanced", "balanced"),
            ("Smallest", "smallest"),
            ("Custom", "custom"),
        ],
        state.get("av1_quality") or "balanced",
    )

    custom_crf = QSpinBox()
    custom_crf.setRange(0, 63)
    custom_crf.setValue(int(state.get("custom_crf", 30)))

    form.addRow("Custom CRF:", custom_crf)

    speed = QSpinBox()

    if "libsvtav1" in available:
        speed.setRange(-2, 13)
    else:
        speed.setRange(0, 8)

    speed.setValue(int(state.get("custom_speed", 7)))

    form.addRow("Encoder speed:", speed)

    container = choice(
        "Output container:",
        [
            ("Original container", "orig"),
            ("MP4", "mp4"),
        ],
        state["container"],
    )

    codec.setToolTip(
        "Preserve the source pixel format. "
        "AV1 selects a compatible encoder for each video. "
        "Audio streams are copied without re-encoding."
    )

    size.setToolTip(
        "Maximum output resolution. Smaller videos "
        "are not upscaled."
    )

    container.setToolTip(
        "Choose the output container without changing "
        "the approved video representation."
    )

    av1.setToolTip(
        "Choose an AV1 quality preset or custom settings."
    )

    def show_field(widget, visible):
        widget.setVisible(visible)

        label = form.labelForField(widget)

        if label is not None:
            label.setVisible(visible)

    def read():
        selected = codec.currentData()

        is_av1 = selected == "av1"
        custom = is_av1 and av1.currentData() == "custom"

        show_field(quality, not is_av1)
        show_field(av1, is_av1)
        show_field(custom_crf, custom)
        show_field(speed, custom)

        return {
            "codec": selected,
            "size": size.currentData(),
            "container": container.currentData(),
            "crf": None if is_av1 else quality.currentData(),
            "av1_quality": av1.currentData() if is_av1 else None,
            "custom_crf": custom_crf.value(),
            "custom_speed": speed.value(),
        }

    def connect(callback):
        for widget in (codec, size, quality, av1, container):
            widget.currentIndexChanged.connect(callback)

        custom_crf.valueChanged.connect(callback)
        speed.valueChanged.connect(callback)

    read()

    return read, connect


def cli(arguments=None):
    import argparse

    from kim_video_workflow_ui import run_video_settings_review
    from kim_destination import preferred_destination_from_settings

    from kim_video_workflow import (
        selected_sources,
        inspect_video_batch,
        parse_video_launcher_arguments,
    )


    parser = argparse.ArgumentParser(
        description="KIMng reviewed video conversion"
    )

    parser.add_argument("--codec", required=True, choices=tuple(CODECS))
    parser.add_argument("--size", required=True, choices=tuple(RESOLUTIONS))
    parser.add_argument("--container", required=True, choices=("orig", "mp4"))
    parser.add_argument("--crf")
    parser.add_argument("--av1-quality")
    parser.add_argument("--custom-crf", default="30")
    parser.add_argument("--custom-speed", default="7")
    args, graphical, app = parse_video_launcher_arguments(
        parser, arguments,
    )

    config = {
        key: getattr(args, key)
        for key in (
            "codec", "size", "container", "crf",
            "av1_quality", "custom_crf", "custom_speed",
        )
    }

    if config["codec"] == "av1" and config["av1_quality"] is None:
        config["av1_quality"] = "balanced"

    config.update(
        mode="convert",
        capabilities=encoder_capabilities(),
        naming=conversion_preferences(),
    )

    if config["av1_quality"] == "custom" and graphical:
        # Native settings expose the custom encoder controls.
        pass
    else:
        resolve_settings(config, config["capabilities"])

    sources = selected_sources(args.sources)

    inspected = inspect_video_batch(
        sources, inspect_audio, {}, graphical
    )

    destination = preferred_destination_from_settings(
        validate=False
    )

    return run_video_settings_review(
        inspected, config, destination, graphical,
        action_name=ACTION_NAME,
        plan=build_conversion_plan,
        populate_source=conversion_source_fields,
        populate_operation=conversion_operation_fields,
        columns=CONVERSION_COLUMNS,
        widths=CONVERSION_WIDTHS,
        describe=conversion_review_values,
        render=render_conversion,
    )


def main():
    from kim_video_workflow import video_main

    return video_main(cli, 'KIMng - Convert Video')


if __name__ == "__main__":
    raise SystemExit(main())
