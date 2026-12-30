"""Shared headless FFmpeg execution and media progress."""

import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

from kim_process import (
    ProcessCancelled,
    SingleFlightCapabilityCache,
    backend_executable_identity,
    checkpoint,
    descriptor_identity,
    identity,
    inspection_context,
    open_inspection_fd,
    run_bounded_process,
    run_process,
)


_VIDEO_ENCODER_LINE = re.compile(r"(?m)^\s*V[A-Z.]{5}\s+(\S+)")
_FFMPEG_ENCODER_CACHE = SingleFlightCapabilityCache(maxsize=8)
_FFMPEG_ENCODER_FORMAT_CACHE = SingleFlightCapabilityCache(maxsize=32)


def ffmpeg_backend_identity():
    """Return the verified executable identity of the active ffmpeg binary."""
    backend = backend_executable_identity("ffmpeg")
    if backend is None:
        return None
    return backend[:7]


def ffmpeg_video_encoders():
    """Return available FFmpeg video encoders, cached per verified backend."""
    checkpoint()
    backend = ffmpeg_backend_identity()
    if backend is None:
        raise ValueError(
            "FFmpeg encoder capabilities could not be queried."
        )

    def probe():
        try:
            result = run_bounded_process(
                [backend[0], "-hide_banner", "-encoders"],
                limit=4 * 1024 * 1024,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(
                "FFmpeg encoder capabilities could not be queried."
            ) from exc

        if result.returncode:
            raise ValueError(
                "FFmpeg encoder capabilities could not be queried."
            )

        output = result.stdout.decode("utf-8", "replace")
        return frozenset(
            match.group(1)
            for match in _VIDEO_ENCODER_LINE.finditer(output)
        )

    try:
        return _FFMPEG_ENCODER_CACHE.get_or_probe(
            backend,
            probe,
            revalidate=lambda: ffmpeg_backend_identity() == backend,
        )
    except ValueError:
        raise ValueError(
            "FFmpeg encoder capabilities could not be queried."
        ) from None


def ffmpeg_encoder_pixel_formats(encoder):
    """Return advertised formats for a verified FFmpeg encoder."""
    checkpoint()

    backend = ffmpeg_backend_identity()

    if backend is None:
        raise ValueError("FFmpeg capabilities are unavailable.")

    if encoder not in ffmpeg_video_encoders():
        raise ValueError(f"Required encoder unavailable: {encoder}")

    def probe():
        result = run_bounded_process(
            [backend[0], "-hide_banner", "-h", f"encoder={encoder}"],
            limit=4 * 1024 * 1024,
            timeout=30,
        )

        if result.returncode:
            raise ValueError(
                f"Cannot inspect pixel formats for {encoder}."
            )

        formats = set()

        for data in (result.stdout, result.stderr):
            for line in data.decode("utf-8", "replace").splitlines():
                label, separator, values = line.strip().partition(":")

                if separator and label == "Supported pixel formats":
                    formats.update(values.split())

        formats = frozenset(formats)

        if not formats:
            raise ValueError(
                f"No supported pixel formats reported for {encoder}."
            )

        return formats

    return _FFMPEG_ENCODER_FORMAT_CACHE.get_or_probe(
        (backend, encoder),
        probe,
        revalidate=lambda: ffmpeg_backend_identity() == backend,
    )


def run_ffmpeg_progress(
    arguments, output, duration, progress, *,
    timeout=1800, source=None, expected=None
):
    """Report encoded media progress, not publication completion."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid expected media duration")
    progress_path = Path(output).parent / "ffmpeg-progress.txt"
    expected_us = max(1, round(duration * 1_000_000))
    offset = 0
    pending_time = None
    last = 0

    progress_path.touch(exist_ok=False)

    def poll():
        nonlocal offset, pending_time, last

        with progress_path.open("rb") as stream:
            stream.seek(offset)

            while True:
                line = stream.readline()

                if not line or not line.endswith(b"\n"):
                    break

                offset = stream.tell()
                key, _, value = line.strip().partition(b"=")

                if key == b"out_time_us":
                    try:
                        pending_time = int(value)
                    except ValueError:
                        pending_time = None

                elif key == b"progress":
                    if pending_time is not None:
                        percent = max(
                            0,
                            min(99, pending_time * 100 // expected_us),
                        )

                        if percent > last:
                            last = percent
                            progress(percent)

                    pending_time = None

    command = [
        arguments[0],
        "-progress", "file:" + str(progress_path),
        "-stats_period", "0.2",
        "-nostats",
        *arguments[1:],
    ]

    try:
        progress(0)

        checkpoint()

        if source is None:
            result = run_process(
                command,
                timeout=timeout,
                on_poll=poll,
                stdin=subprocess.DEVNULL,
            )
        else:
            result = protected_video_command(
                source,
                command,
                expected=expected,
                timeout=timeout,
                on_poll=poll,
            )

        if result.returncode:
            raise ValueError(
                result.stderr.decode(errors="replace").strip()
                or f"{arguments[0]} failed."
            )

        checkpoint()

        poll()
        checkpoint()
        progress(100)
        return result

    finally:
        progress_path.unlink(missing_ok=True)


def protected_video_command(
    source, arguments, *,
    expected=None,
    limit=32 * 1024 * 1024,
    timeout=90,
    own_group=None,
    on_poll=None,
):
    """Execute a media tool with seekable, no-atime source input."""
    source = str(source)
    arguments = list(arguments)

    positions = [
        index
        for index in range(len(arguments) - 1)
        if arguments[index] == "-i"
        and arguments[index + 1] == source
    ]

    if len(positions) != 1:
        raise ValueError(
            "Expected exactly one protected video input."
        )

    checkpoint()

    before = identity(source)
    atime = os.lstat(source).st_atime_ns

    if expected is not None and list(expected) != before:
        raise ValueError("Video changed since inspection.")

    fd = open_inspection_fd(source)

    try:
        if (
            descriptor_identity(fd) != before
            or identity(source) != before
            or os.lstat(source).st_atime_ns != atime
        ):
            raise ValueError(
                "Video changed while opening protected input."
            )

        arguments[positions[0] + 1] = "fd:"

        result = run_bounded_process(
            arguments,
            stdin=fd,
            limit=limit,
            timeout=timeout,
            own_group=own_group,
            on_poll=on_poll,
        )

        if (
            descriptor_identity(fd) != before
            or identity(source) != before
            or os.fstat(fd).st_atime_ns != atime
            or os.lstat(source).st_atime_ns != atime
        ):
            raise ValueError(
                "Video changed during protected processing."
            )

        checkpoint()

        return result

    finally:
        os.close(fd)


def encode_with_progress(
    source, arguments, *, expected, output,
    duration, progress, timeout,
):
    return run_ffmpeg_progress(
        arguments,
        output,
        duration,
        lambda percent: progress(
            f"Encoding: {percent}%"
        ),
        timeout=timeout,
        source=source,
        expected=expected,
    )


def primary_video_stream(info):
    """Return the primary non-attached-picture video stream, if present."""
    videos = (info or {}).get("video") or []
    return next(
        (
            stream for stream in videos
            if not stream.get("disposition", {}).get("attached_pic")
        ),
        videos[0] if videos else None,
    )


def video_omission_warning(entries, *, video_copied=None):
    """Build a concise, gettext-pluralized warning outside review tables."""
    from kim_translation import tr, trn

    affected = [
        entry for entry in entries
        if entry.get("status") == "change" and entry.get("omitted_streams")
    ]
    if not affected:
        return ""

    if video_copied is None:
        video_copied = all(
            entry.get("mode") == "mute" and entry.get("encoder") == "copy"
            for entry in affected
        )

    total_streams = sum(len(entry["omitted_streams"]) for entry in affected)

    if len(affected) == 1 and len(entries) == 1:
        if video_copied:
            return trn(
                "Warning: {count} auxiliary data stream will be omitted. "
                "Video quality will remain unchanged.",
                "Warning: {count} auxiliary data streams will be omitted. "
                "Video quality will remain unchanged.",
                total_streams,
            ).format(count=total_streams)
        return trn(
            "Warning: {count} auxiliary stream will be omitted.",
            "Warning: {count} auxiliary streams will be omitted.",
            total_streams,
        ).format(count=total_streams)

    video_part = trn(
        "Warning: {count} video will omit auxiliary streams",
        "Warning: {count} videos will omit auxiliary streams",
        len(affected),
    ).format(count=len(affected))
    stream_part = trn(
        "({total} stream total).",
        "({total} streams total).",
        total_streams,
    ).format(total=total_streams)
    message = f"{video_part} {stream_part}"
    if video_copied:
        message += " " + tr("Video quality will remain unchanged.")
    return message


def omitted_stream_labels(streams):
    """Format concise, factual labels for omitted auxiliary streams."""
    labels = []

    for stream in streams:
        kind = stream.get("codec_type", "unknown")
        tag = (stream.get("codec_tag_string") or "").strip()

        if (
            kind == "video"
            and stream.get("disposition", {}).get("attached_pic")
        ):
            labels.append("video (attached picture)")
        elif tag and tag != "[0][0][0][0]":
            labels.append(f"{kind} ({tag})")
        else:
            labels.append(kind)

    return ", ".join(sorted(set(labels)))


def contact_stamp(source):
    return list(identity(str(source)))


def contact_command(
    args, cancelled=lambda: False, own_group=True,
    *, source=None, expected=None,
):
    """Use shared bounded execution for inspection and frame capture."""
    from contextvars import copy_context
    from kim_process import cancelled as inherited_cancelled

    parent_context = copy_context()

    def combined_cancelled():
        return (
            cancelled()
            or parent_context.run(inherited_cancelled)
        )

    with inspection_context(cancelled=combined_cancelled):
        try:
            if source is None:
                result = run_bounded_process(
                    args,
                    stdin=subprocess.DEVNULL,
                    limit=32 * 1024 * 1024,
                    timeout=90,
                    own_group=own_group,
                )
            else:
                result = protected_video_command(
                    source,
                    args,
                    expected=expected,
                    own_group=own_group,
                )
        except ProcessCancelled:
            raise
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "Video inspection or extraction timed out"
            ) from exc

        if combined_cancelled():
            raise ProcessCancelled("Contact sheet cancelled")

    if result.returncode:
        raise RuntimeError(
            result.stderr.decode("utf-8", errors="replace").strip()
            or "Video processing failed"
        )

    return result.stdout


def contact_probe(source, cancelled=lambda: False, own_group=True):
    before = contact_stamp(source)

    output = contact_command([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries",
        "format=duration,size:stream=width,height,codec_name,"
        "avg_frame_rate,duration:stream_side_data=rotation",
        "-of", "json", "-i", str(source),
    ], cancelled, own_group, source=source, expected=before)

    data = json.loads(output)

    if not data.get("streams"):
        raise ValueError("No video stream found")

    stream = data["streams"][0]
    container = data.get("format", {})

    duration = None

    for value in (
        stream.get("duration"),
        container.get("duration"),
    ):
        try:
            number = float(value)
        except (ValueError, TypeError):
            continue

        if math.isfinite(number) and number > 0:
            duration = number
            break

    if duration is None:
        raise ValueError("Video duration is unavailable")

    width = int(stream.get("width", 0))
    height = int(stream.get("height", 0))

    if width < 1 or height < 1:
        raise ValueError("Video dimensions are unavailable")

    try:
        numerator, denominator = (
            stream.get("avg_frame_rate", "0/1").split("/")
        )
        fps = float(numerator) / float(denominator)
    except (ValueError, ZeroDivisionError):
        fps = 0

    rotation = 0.0

    for side_data in stream.get("side_data_list", []):
        if "rotation" not in side_data:
            continue

        rotation = float(side_data["rotation"])

        if not math.isfinite(rotation):
            raise ValueError("Invalid video display rotation.")

        break

    normalized_rotation = rotation % 360

    if math.isclose(
        normalized_rotation % 90, 0, abs_tol=0.001
    ):
        display_width, display_height = (
            (height, width)
            if round(normalized_rotation / 90) % 2
            else (width, height)
        )
    else:
        display_width = display_height = None

    if contact_stamp(source) != before:
        raise ValueError("Video changed during inspection")

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "rotation": rotation,
        "display_width": display_width,
        "display_height": display_height,
        "codec": stream.get("codec_name", "Unknown"),
        "fps": fps,
        "size": before[2],
        "identity": before,
        "name": Path(source).name,
    }
