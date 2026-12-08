"""Shared headless FFmpeg execution and media progress."""

import math
import os
from pathlib import Path
import subprocess

from kim_process import (
    checkpoint,
    descriptor_identity,
    open_inspection_fd,
    run_bounded_process,
    run_process,
)
from kim_preview import identity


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
