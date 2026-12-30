"""Headless Python compression planning, protected inspection, encoding and publication.

This module is intentionally independent of Qt, KDialog and graphical sessions.
It consumes approved compression plans, reuses verified preview artifacts when
available, encodes via protected O_NOATIME stdin descriptors, and publishes
atomically through verified directory descriptors.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from kim_translation import tr as _shared_tr
import os
from pathlib import Path
import re
import stat
from typing import Callable

from kim_compress_artifact import (
    ArtifactCache,
    CompressionOptions,
)
from kim_destination import (
    PostPublicationDurabilityError,
    logical_absolute,
    publish_reviewed_derivative,
    verify_entry,
)
from kim_plan_validation import verify_plan
from kim_process import (
    ProcessCancelled,
    check_source,
    checkpoint,
    has_apng_control_chunk,
    inspection_context,
    open_inspection_fd,
    private_stage_workspace,
    run_process,
    source_token,
    stage as report_stage,
)
from kim_image_encoding import verify_encoded_still_image

SUPPORTED_FORMATS = ("JPEG", "PNG", "WEBP", "AVIF", "JXL")
from kim_selection import pdf_descriptor

# Named prefills for CLI requests and the editable Compression Settings.
# Values are the lossy quality and PNG compression level, respectively.
COMPRESSION_PRESETS = {"recommended": (85, 6), "maximum": (70, 9)}
_PRESET_FLAGS = {f"--{name}": name for name in COMPRESSION_PRESETS}


def _translator() -> Callable[[str], str]:
    return _shared_tr


@dataclass(frozen=True)
class CompressionRequest:
    """Validated CLI request for Compression."""

    preset: str  # '', 'recommended', 'maximum', 'custom'
    interactive: bool
    quality: int | None
    png_level: int
    jpeg_scan: str  # Automatic, Baseline or Progressive
    jpeg_optimize: bool
    output_dir: str | None
    raw_files: tuple[str, ...]
    preset_label: str = ""


@dataclass(frozen=True)
class CompressionItemResult:
    """Structured per-image execution outcome."""

    source: str
    target: str
    status: str  # 'ok', 'failed', 'cancelled', 'skipped'
    error: str = ""
    format_name: str = ""
    original_bytes: int = 0
    output_bytes: int | None = None
    used_artifact: bool = False
    durability_warning: str = ""
    unprocessed: bool = False


@dataclass
class CompressionBatchResult:
    """Structured aggregate batch execution outcome."""

    policy: str
    options: CompressionOptions
    results: list[CompressionItemResult] = field(default_factory=list)
    ok: int = 0
    failed: int = 0
    cancelled: int = 0
    skipped: int = 0
    original_bytes: int = 0
    output_bytes: int = 0
    measured: int = 0
    formats_used: list[str] = field(default_factory=list)
    settings_summary: str = ""
    stopped: bool = False
    warnings: list[str] = field(default_factory=list)

    def detail_lines(self) -> list[str]:
        tr = _translator()
        lines: list[str] = []
        failed_items = [
            (f"{r.source}: {r.error}" if r.error else r.source)
            for r in self.results if r.status == "failed"
        ]
        cancelled_items = [r.source for r in self.results if r.status == "cancelled"]
        skipped_items = [
            f"{r.source}: {r.error}" if r.error else r.source
            for r in self.results if r.status == "skipped"
        ]
        if failed_items:
            lines.append(tr("Failed files (first 10):"))
            lines.extend(failed_items[:10])
        if cancelled_items:
            lines.append(tr("Cancelled files:"))
            lines.extend(cancelled_items)
        if skipped_items:
            lines.append(tr("Skipped files:"))
            lines.extend(skipped_items)
        if self.warnings:
            lines.append(tr("Warnings:"))
            lines.extend(self.warnings)
        return lines

    @property
    def succeeded_all(self) -> bool:
        return (
            self.failed == 0
            and self.cancelled == 0
            and self.skipped == 0
            and not self.stopped
        )


def parse_compress_args(argv: list[str] | tuple[str, ...]) -> CompressionRequest:
    """Parse Compression CLI arguments, preserving all established flags and positional forms."""
    tr = _translator()
    args = list(argv)
    quality_raw = ""
    output_dir = None
    custom = False
    preset = ""
    jpeg_scan = ""
    jpeg_optimize = False
    interactive = False
    png_level = 6
    raw_files: list[str] = []

    if args and args[0].startswith("--"):
        index = 0
        while index < len(args):
            token = args[index]
            if token in _PRESET_FLAGS:
                preset = _PRESET_FLAGS[token]
                index += 1
            elif token == "--interactive":
                interactive = True
                index += 1
            elif token == "--quality":
                if index + 1 >= len(args):
                    raise ValueError("compress: --quality needs a value")
                quality_raw = args[index + 1]
                index += 2
            elif token == "--jpeg-progressive":
                if jpeg_scan:
                    raise ValueError("compress: select one JPEG scan mode")
                jpeg_scan = "Plane"
                index += 1
            elif token == "--jpeg-baseline":
                if jpeg_scan:
                    raise ValueError("compress: select one JPEG scan mode")
                jpeg_scan = "None"
                index += 1
            elif token == "--jpeg-optimize":
                jpeg_optimize = True
                index += 1
            elif token == "--output-dir":
                if index + 1 >= len(args):
                    raise ValueError("compress: --output-dir needs a value")
                output_dir = args[index + 1]
                index += 2
            elif token == "--custom":
                custom = True
                index += 1
            elif token == "--":
                raw_files.extend(args[index + 1:])
                break
            else:
                raise ValueError(f"compress: unknown option {token}")
    else:
        if len(args) >= 1:
            quality_raw = args[0]
        if len(args) >= 2:
            output_dir = args[1]
        if len(args) >= 3:
            raw_files.extend(args[2:])

    if custom:
        preset = "custom"
        interactive = True

    if interactive and not preset:
        raise ValueError("compress: --interactive requires --recommended, --maximum or --custom")

    preset_label = ""
    if preset in COMPRESSION_PRESETS:
        quality, png_level = COMPRESSION_PRESETS[preset]
        quality_raw = str(quality)
        preset_label = tr("Maximum") if preset == "maximum" else tr("Recommended")
    elif preset == "custom":
        preset_label = tr("Custom")

    quality: int | None = None
    if not interactive:
        if not re.fullmatch(r"[0-9]{1,3}", quality_raw):
            raise ValueError(tr("Compression quality must be 1-100."))
        quality = int(quality_raw, 10)
        if not 1 <= quality <= 100:
            raise ValueError(tr("Compression quality must be 1-100."))
    elif quality_raw:
        if re.fullmatch(r"[0-9]{1,3}", quality_raw):
            parsed = int(quality_raw, 10)
            if 1 <= parsed <= 100:
                quality = parsed

    return CompressionRequest(
        preset=preset,
        interactive=interactive,
        quality=quality,
        png_level=png_level,
        jpeg_scan=jpeg_scan or "Plane",
        jpeg_optimize=jpeg_optimize,
        output_dir=output_dir,
        raw_files=tuple(raw_files),
        preset_label=preset_label,
    )


def load_compression_affix(env: dict[str, str] | None = None) -> tuple[str, str]:
    """Read Compression naming preferences from the shared reader."""
    from kim_settings_file import read_affix_preferences

    values = read_affix_preferences({
        "KIM_AFFIX_COMPRESSED": "compressed",
    }, env=env)

    return (
        values["KIM_AFFIX_COMPRESSED"],
        values["KIM_NAME_AFFIX_POSITION"],
    )


from kim_process import trace_span


def validate_compression_source(
    raw: str,
    seen_identities: set[tuple[int, int]],
) -> tuple[str, tuple[int, ...], bool]:
    """Validate one regular source file and return (logical_path, token, is_pdf)."""
    checkpoint()

    if not raw or "\n" in raw or "\r" in raw:
        raise ValueError(f"Unsupported source path: {raw!r}")
    logical = logical_absolute(raw)
    try:
        fd = open_inspection_fd(logical)
    except OSError as exc:
        raise ValueError(f"Cannot inspect source file {logical}: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Source must be an independent regular file: {logical}")
        if pdf_descriptor(fd):
            return logical, source_token(info), True
        key = (info.st_dev, info.st_ino)
        if key in seen_identities:
            raise ValueError(f"The same file was selected more than once: {logical}")
        seen_identities.add(key)
        return logical, source_token(info), False
    finally:
        os.close(fd)


@trace_span("admission.selection")
def collect_valid_sources(raw_paths: list[str] | tuple[str, ...]) -> list[str]:
    """Validate selected regular image files, preserving logical directory aliases."""
    valid: list[str] = []
    seen_identities: set[tuple[int, int]] = set()

    for raw in raw_paths:
        logical, _token, is_pdf = validate_compression_source(raw, seen_identities)
        if not is_pdf:
            valid.append(logical)

    return valid


MAX_AUX_INSPECTION_BYTES = 128 * 1024 * 1024


def _primary_jpeg_sdr_fallback(data: bytes, *, has_hdr: bool, has_motion: bool) -> dict | None:
    """Qualify a primary SDR JPEG derivative when HDR/Motion Photo cannot be preserved."""
    from kim_jpeg_gainmap import (
        EXTENDED_XMP,
        GainMapError,
        _is_c2pa_app11,
        digest,
        inspect_container_full,
        payload,
        scan,
    )

    if data.endswith(b"SEFT"):
        return None
    try:
        inspected = inspect_container_full(data, allow_iso_xmp_reconcile=True)
    except (GainMapError, ValueError):
        return None

    _end, segments = scan(data)
    signed = any(
        seg.marker == 0xEB and _is_c2pa_app11(payload(data, seg))
        for seg in segments
    )
    has_extended_xmp = any(
        seg.marker == 0xE1 and payload(data, seg).startswith(EXTENDED_XMP)
        for seg in segments
    )
    discarded = []
    if has_hdr or inspected.layout.gain is not None:
        discarded.append("HDR gain map")
    if has_motion or len(inspected.layout.video) > 0:
        discarded.append("Motion Photo video")
    if has_extended_xmp:
        discarded.append("Extended XMP camera metadata")
    if signed:
        discarded.append("C2PA Content Credentials")
    if not discarded:
        return None

    if len(discarded) == 1:
        discarded_text = discarded[0]
    elif len(discarded) == 2:
        discarded_text = f"{discarded[0]} and {discarded[1]}"
    else:
        discarded_text = ", ".join(discarded[:-1]) + f", and {discarded[-1]}"

    return {
        "mode": "primary-jpeg",
        "source_sha256": digest(data),
        "base_dimensions": [inspected.base_header.width, inspected.base_header.height],
        "discarded": discarded,
        "c2pa_removed": signed,
        "warning": (
            f"Standard SDR JPEG derivative: {discarded_text} "
            "will not be retained. Original file is unchanged."
        ),
    }


def _is_stale_sdr_fallback_segment(seg, p: bytes) -> bool:
    """Return True if a JPEG APP segment references discarded aux/HDR/Motion/C2PA payloads."""
    from kim_jpeg_gainmap import EXTENDED_XMP, ISO, MPF, XMP, _is_c2pa_app11
    from kim_recipe_image import _JPEG_AUXILIARY_XMP_MARKERS

    if seg.marker == 0xE2 and (p.startswith(ISO) or p.startswith(MPF)):
        return True
    if seg.marker == 0xE1 and p.startswith(EXTENDED_XMP):
        return True
    if seg.marker == 0xE1 and p.startswith(XMP):
        pkt = p[len(XMP):]
        if any(marker in pkt for marker in _JPEG_AUXILIARY_XMP_MARKERS):
            return True
    if seg.marker == 0xEB and _is_c2pa_app11(p):
        return True
    return False


def _verify_sdr_fallback_output(output_path: Path, expected_info: dict) -> None:
    """Verify an SDR fallback derivative has exact dimensions and no stale aux markers."""
    from kim_jpeg_gainmap import (
        header,
        payload,
        protected_read,
        scan,
    )

    data = protected_read(str(output_path))
    end, segments = scan(data)
    if end != len(data):
        raise ValueError("SDR fallback output contains unexpected trailing data")
    out_header = header(data)
    expected_dims = tuple(expected_info["base_dimensions"])
    if (out_header.width, out_header.height) != expected_dims:
        raise ValueError("SDR fallback output dimensions differ from approved primary")
    for seg in segments:
        if _is_stale_sdr_fallback_segment(seg, payload(data, seg)):
            raise ValueError("SDR fallback output retained stale auxiliary/HDR/Motion/C2PA segment")


def _verify_jpeg_has_no_auxiliary_payload(
    fd: int,
    size: int,
    *,
    allow_descriptive_sef: bool = False,
    observe_dependent_mpf=None,
    observe_sdr_fallback=None,
) -> bytes:
    """Fail-closed check ensuring a JPEG has no HDR, SEF, Motion Photo or unknown trailer.

    Uses bounded reads with cancellation checkpoints, reuses kim_jpeg_gainmap.scan,
    inspects all APP segments (including multiple XMP packets), and distinguishes
    resource-limit errors from confirmed auxiliary content or malformed structure.
    """
    checkpoint()
    if size <= 4:
        raise ValueError("Malformed or truncated JPEG structure; cannot verify absence of auxiliary content")
    if size > MAX_AUX_INSPECTION_BYTES:
        raise ValueError("JPEG exceeds the 128 MiB auxiliary-content inspection limit")

    chunks: list[bytes] = []
    offset = 0
    while offset < size:
        checkpoint()
        block = os.pread(fd, min(1024 * 1024, size - offset), offset)
        if not block:
            break
        chunks.append(block)
        offset += len(block)

    data = b"".join(chunks)
    if len(data) != size or not data.startswith(b"\xff\xd8"):
        raise ValueError("Malformed or unreadable JPEG structure; cannot verify absence of auxiliary content")

    from kim_jpeg_gainmap import EXTENDED_XMP, ISO, MPF, XMP, GainMapError, payload, scan

    try:
        end, segments = scan(data)
    except GainMapError as exc:
        raise ValueError(
            "Malformed or unreadable JPEG structure; cannot verify absence of auxiliary content: "
            + str(exc)
        ) from exc

    trailer = data[end:]

    # Classify all detected auxiliary representations before reporting so
    # HDR gain maps are distinguished from Motion Photo embedded video and MPF.
    has_sef = bool(trailer and data.endswith(b"SEFT"))
    has_iso = False
    has_mpf = False
    has_ext_xmp = False
    has_hdr_xmp = False
    has_motion_xmp = False
    has_container_dir = False

    for seg in segments:
        if seg.marker == 0xE2:
            p = payload(data, seg)
            if p.startswith(ISO):
                has_iso = True
            elif p.startswith(MPF):
                has_mpf = True
        elif seg.marker == 0xE1:
            p = payload(data, seg)
            if p.startswith(EXTENDED_XMP):
                has_ext_xmp = True
            elif p.startswith(XMP):
                pkt = p[len(XMP):]
                if b"hdrgm:" in pkt or b"GainMap" in pkt:
                    has_hdr_xmp = True
                if b"MicroVideo" in pkt or b"MotionPhoto" in pkt:
                    has_motion_xmp = True
                if b"Container:Directory" in pkt:
                    has_container_dir = True

    has_mp4_trailer = bool(len(trailer) >= 8 and trailer[4:8] == b"ftyp")
    has_hdr = has_iso or has_hdr_xmp
    has_motion = has_motion_xmp or has_mp4_trailer

    if (has_hdr or has_motion) and observe_sdr_fallback is not None:
        fallback = _primary_jpeg_sdr_fallback(
            data, has_hdr=has_hdr, has_motion=has_motion
        )
        if fallback is not None:
            observe_sdr_fallback(data, fallback)
            return b""

    if has_hdr and has_motion:
        raise ValueError(
            "Compression cannot safely preserve HDR gain map and Motion Photo embedded video"
        )
    if has_hdr:
        raise ValueError(
            "Compression cannot safely preserve HDR gain map auxiliary content"
        )
    if has_motion:
        raise ValueError(
            "Compression cannot safely preserve Motion Photo embedded video"
        )
    if has_mpf:
        if observe_dependent_mpf is not None:
            from kim_jpeg_gainmap import (
                inspect_dependent_thumbnail_mpf,
            )

            try:
                observation = inspect_dependent_thumbnail_mpf(data)
            except GainMapError as exc:
                raise ValueError(
                    "Compression cannot safely preserve MPF "
                    f"auxiliary JPEG images: {exc}"
                ) from exc

            observe_dependent_mpf(data, observation)
            return b""

        raise ValueError(
            "Compression cannot safely preserve MPF auxiliary JPEG images"
        )
    if has_ext_xmp:
        raise ValueError(
            "Compression cannot safely preserve Extended XMP auxiliary content"
        )
    if has_container_dir:
        raise ValueError(
            "Compression cannot safely preserve embedded container directory auxiliary content"
        )

    if has_sef:
        if not allow_descriptive_sef:
            raise ValueError(
                "Compression cannot safely preserve Samsung SEF auxiliary content"
            )

        from kim_samsung_sef import (
            qualify_descriptive_sef_data,
            SEFError,
        )

        try:
            return qualify_descriptive_sef_data(
                data,
                end=end,
                segments=segments,
            )
        except SEFError as exc:
            raise ValueError(
                "Compression cannot safely preserve "
                f"Samsung SEF auxiliary content: {exc}"
            ) from exc

    if trailer:
        if not any(trailer):
            description = "zero-byte padding"
        elif trailer.startswith(bytes((255, 216))):
            description = "appended JPEG image"
        else:
            description = "unclassified trailing data"

        raise ValueError(
            "Compression cannot safely preserve "
            f"{description} after JPEG end-of-image"
        )

    return b""


def check_compression_eligibility(
    source: Path,
    expected_token: tuple[int, ...] | None = None,
    *,
    limits: tuple[str, ...] = (),
    env: dict[str, str] | None = None,
    timeout: int = 60,
    observed_format=None,
    observe_auxiliary=None,
    observe_fallback=None,
) -> tuple[str, int, int]:
    """Shared headless eligibility & format inspection boundary (R02, R03).

    Identifies actual format and dimensions via protected O_NOATIME stdin,
    rejects APNG and multi-frame images, and fails closed on JPEG HDR/SEF/Motion
    Photo/malformed auxiliary structures.
    """
    checkpoint()
    with os.fdopen(open_inspection_fd(source), "rb") as stream:
        info = os.fstat(stream.fileno())
        observed = source_token(info)
        if expected_token is not None and observed != expected_token:
            raise ValueError("Source changed while opening for compression")
        token = expected_token if expected_token is not None else observed

        from kim_selection import require_raster_action_header
        require_raster_action_header(os.pread(stream.fileno(), 26, 0))

        from kim_image_encoding import (
            inspect_image_descriptor, is_jxl_signature, qualify_jxl_recompression,
        )
        if is_jxl_signature(os.pread(stream.fileno(), 12, 0)):
            if observed_format is not None:
                observed_format("JXL")
            header = qualify_jxl_recompression(source, token, timeout)
            check_source(source, token)
            return "JXL", header.width, header.height

        completed = inspect_image_descriptor(
            stream.fileno(),
            fields="%m %w %h %n\n",
            limits=limits,
            timeout=timeout,
            env=env,
        )
        if completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(detail or "Could not identify source image")

        lines = completed.stdout.decode(
            "ascii", errors="strict"
        ).strip().splitlines()

        if not lines:
            raise ValueError(
                "Could not identify source image"
            )

        fields = lines[0].split()

        if (
            len(fields) != 4
            or not fields[0].isalnum()
            or not all(
                field.isascii() and field.isdecimal()
                and int(field) > 0
                for field in fields[1:]
            )
        ):
            raise ValueError(
                "Invalid source image observation"
            )

        coder = fields[0].upper()
        width, height, frame_count = map(
            int, fields[1:]
        )

        if observed_format is not None:
            observed_format(coder)

        if len(lines) != 1 or frame_count != 1:
            raise ValueError(
                "Compression requires a single-frame "
                "JPEG, PNG, WebP or AVIF image"
            )

        if coder not in (
            "JPEG", "PNG", "WEBP", "AVIF"
        ):
            raise ValueError(
                "Unsupported format for compression"
            )

        if coder == "PNG" and has_apng_control_chunk(os.dup(stream.fileno())):
            raise ValueError("Animated PNG cannot be compressed as a still image")

        if coder == "WEBP":
            from kim_image_encoding import verify_still_container
            verify_still_container(source, token, coder)

        if coder == "AVIF":
            from kim_image_encoding import verify_raster_transform_input

            verify_raster_transform_input(source, coder)

        if coder == "JPEG":
            has_mpf = []
            fallbacks = []

            def _record_fallback(_data, info):
                fallbacks.append(info)
                if observe_fallback is not None:
                    observe_fallback(info)

            sef_suffix = _verify_jpeg_has_no_auxiliary_payload(
                stream.fileno(),
                info.st_size,
                allow_descriptive_sef=True,
                observe_dependent_mpf=lambda data, observation: has_mpf.append(True),
                observe_sdr_fallback=_record_fallback,
            )
            if observe_auxiliary is not None:
                observe_auxiliary(bool(sef_suffix or has_mpf or fallbacks))
        elif observe_auxiliary is not None:
            observe_auxiliary(False)

        if source_token(os.fstat(stream.fileno())) != token:
            raise ValueError("Source changed during compression inspection")

    check_source(source, token)
    return coder, width, height


@dataclass(frozen=True)
class VerifiedCompressionSource:
    """Successful eligibility inspection bound to source identity."""

    source: str
    identity: tuple[int, ...]
    coder: str
    width: int
    height: int

    def __post_init__(self):
        if (
            len(self.identity) != 5
            or self.coder not in SUPPORTED_FORMATS
            or type(self.width) is not int
            or type(self.height) is not int
            or self.width <= 0
            or self.height <= 0
        ):
            raise ValueError(
                "Invalid verified compression inspection"
            )

    def validate(self, source, expected):
        checkpoint()

        source = Path(source)

        if (
            str(source.absolute()) != self.source
            or tuple(expected) != self.identity
        ):
            raise ValueError(
                "Compression inspection identity mismatch"
            )

        check_source(source, self.identity)

        return self.coder, self.width, self.height


def encode_compression_image(
    source: Path,
    expected_token: tuple[int, ...],
    coder: str,
    options: CompressionOptions,
    output_path: Path,
    *,
    limits: tuple[str, ...] = (),
    timeout: int = 180,
    env: dict[str, str] | None = None,
) -> None:
    """Encode using the common protected image encoder."""
    from kim_image_encoding import (
        run_protected_image_encoder,
        verify_raster_transform_input,
    )

    if coder == "JXL":
        from kim_image_encoding import recompress_jxl
        recompress_jxl(source, expected_token, Path(output_path), options.settings(coder), timeout)
        return

    if coder == "AVIF":
        check_source(source, expected_token)
        verify_raster_transform_input(source, coder)
        check_source(source, expected_token)
    from kim_samsung_sef import restore_descriptive_sef_file

    sef_suffix = b""
    dependent_mpf = []
    sdr_fallback = []

    def observe_mpf(data, observation):
        dependent_mpf.append((data, observation))

    def observe_fallback(data, info):
        sdr_fallback.append((data, info))

    if coder == "JPEG":
        checkpoint()
        check_source(source, expected_token)

        with os.fdopen(
            open_inspection_fd(source), "rb"
        ) as stream:
            info = os.fstat(stream.fileno())

            if source_token(info) != expected_token:
                raise ValueError(
                    "JPEG source changed before compression"
                )

            sef_suffix = _verify_jpeg_has_no_auxiliary_payload(
                stream.fileno(),
                info.st_size,
                allow_descriptive_sef=True,
                observe_dependent_mpf=observe_mpf,
                observe_sdr_fallback=observe_fallback,
            )

            if source_token(
                os.fstat(stream.fileno())
            ) != expected_token:
                raise ValueError(
                    "JPEG source changed during compression inspection"
                )

        check_source(source, expected_token)

    arguments = [
        "magick",
        *limits,
        f"{coder}:-",
        "+profile",
        "!{icc,exif}",
        "+set",
        "comment",
        *options.flags(coder),
        f"{coder}:{output_path}",
    ]

    completed = run_protected_image_encoder(
        source,
        expected_token,
        arguments,
        timeout=timeout,
        env=env,
    )

    if completed.returncode != 0:
        detail = completed.stderr.decode(
            "utf-8", errors="replace"
        ).strip()

        raise ValueError(
            detail or "Compression encoder failed"
        )

    if sdr_fallback:
        import tempfile
        from kim_recipe_image import _restore_extended_jpeg_metadata

        checkpoint()
        source_data, _info = sdr_fallback[0]
        output_path = Path(output_path)
        with tempfile.TemporaryDirectory(
            prefix=".kimng-sdr-meta-",
            dir=output_path.parent,
        ) as workspace:
            metadata_source = Path(workspace) / "metadata-source.jpg"
            metadata_source.write_bytes(source_data)
            _restore_extended_jpeg_metadata(
                metadata_source,
                output_path,
                ["-EXIF", "-XMP", "-IPTC"],
            )
        check_source(source, expected_token)

    elif dependent_mpf:
        from kim_jpeg_gainmap import (
            protected_read,
            rebuild_dependent_thumbnail_mpf,
        )

        checkpoint()

        source_data, observation = dependent_mpf[0]

        encoded = protected_read(str(output_path))

        rebuilt = rebuild_dependent_thumbnail_mpf(
            source_data, encoded, observed=observation
        )

        check_source(source, expected_token)

        # Caller-owned private preview or execution staging.
        output_path = Path(output_path)
        output_path.write_bytes(rebuilt)

    elif sef_suffix:
        checkpoint()
        restore_descriptive_sef_file(output_path, sef_suffix)

    check_source(source, expected_token)






@trace_span("output.verification", detail=False)
def verify_compression_jpeg_preservation(
    source,
    expected_token,
    output_path,
    *,
    reviewed_entry=None,
):
    """Verify qualified JPEG auxiliary preservation in final staging."""

    from kim_jpeg_gainmap import protected_read, scan
    from kim_samsung_sef import descriptive_sef_suffix

    dependent_mpf = []
    sdr_fallback = []

    def observe_mpf(data, observation):
        dependent_mpf.append((data, observation))

    def observe_fallback(data, info):
        sdr_fallback.append((data, info))

    checkpoint()
    check_source(source, expected_token)

    with os.fdopen(
        open_inspection_fd(source), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())

        if source_token(info) != expected_token:
            raise ValueError(
                "JPEG source changed before SEF verification"
            )

        expected = _verify_jpeg_has_no_auxiliary_payload(
            stream.fileno(),
            info.st_size,
            allow_descriptive_sef=True,
            observe_dependent_mpf=observe_mpf,
            observe_sdr_fallback=observe_fallback,
        )

        if source_token(
            os.fstat(stream.fileno())
        ) != expected_token:
            raise ValueError(
                "JPEG source changed during SEF verification"
            )

    if sdr_fallback:
        from kim_review_classification import PARTIAL

        fallback = sdr_fallback[0][1]
        if reviewed_entry is not None and (
            reviewed_entry.get("preservation_class") != PARTIAL
            or fallback["warning"] not in (reviewed_entry.get("warnings") or ())
        ):
            raise ValueError("HDR or Motion Photo SDR fallback was not disclosed in the approved plan.")
        _verify_sdr_fallback_output(Path(output_path), fallback)
    elif dependent_mpf:
        from kim_jpeg_gainmap import verify_dependent_thumbnail_mpf

        source_data, original = dependent_mpf[0]

        verify_dependent_thumbnail_mpf(
            source_data,
            protected_read(str(output_path)),
            original=original,
        )

    elif expected:
        data = protected_read(str(output_path))
        end, _ = scan(data)

        actual = descriptive_sef_suffix(
            data,
            jpeg_end=end,
        )

        if actual != expected:
            raise ValueError(
                "Compression output did not preserve "
                "the approved Samsung SEF trailer"
            )

    check_source(source, expected_token)
    checkpoint()


def _format_settings_summary(
    options: CompressionOptions,
    formats_used: list[str],
    preset_label: str = "",
    preset_adjusted: bool = False,
) -> str:
    tr = _translator()
    sections: list[str] = []
    if preset_label:
        label = preset_label
        if preset_adjusted and label != tr("Custom"):
            label = f"{label} {tr('(adjusted)')}"
        sections.append(f"{tr('Starting preset:')} {label}")

    for fmt in formats_used:
        if fmt == "JPEG":
            scan_mode = {
                "": tr("Automatic"),
                "None": tr("Baseline"),
                "Plane": tr("Progressive"),
            }[options.jpeg_scan]
            opt = tr("Yes") if options.jpeg_optimize else tr("No")
            sections.append(
                f"{tr('JPEG quality:')} {options.jpeg_quality}\n"
                f"{tr('JPEG encoding mode:')} {scan_mode}\n"
                f"{tr('JPEG Huffman optimization:')} {opt}"
            )
        elif fmt == "PNG":
            sections.append(f"{tr('Compression level:')} {options.png_level}")
        elif fmt in ("WEBP", "JXL"):
            sections.append(options.description(fmt))
        elif fmt == "AVIF":
            sections.append(f"{tr('AVIF lossy quality:')} {options.avif_quality}")

    return "\n\n".join(sections)


def _stage_filename(target: Path) -> str:
    name = target.name
    if "." in name and not (name.startswith(".") and name.count(".") == 1):
        ext = "." + name.rsplit(".", 1)[1]
    else:
        ext = ""
    return f"output{ext}"


_LARGE_AVIF_PIXELS = 12_000_000


def _compression_concurrency_budget(entries: list[dict]) -> tuple[dict, int | None]:
    """Compute resource-aware concurrency and encoder-thread limits for Compression."""
    from kim_process import derivative_worker_budget

    checkpoint()

    try:
        requested = int(os.environ.get("KIMNG_BATCH_WORKERS", "4"))
    except ValueError:
        requested = 1
    requested = max(1, min(4, requested))

    change_entries = [
        entry for entry in entries
        if entry.get("status") == "change" and entry.get("target")
    ]

    eligible = len(change_entries) > 1
    limit_workers = False

    if eligible:
        for entry in change_entries:
            checkpoint()
            facts = entry.get("preview_source")
            if (
                entry.get("publication") != "create"
                or not isinstance(facts, dict)
                or facts.get("format") not in SUPPORTED_FORMATS
                or type(facts.get("width")) is not int
                or type(facts.get("height")) is not int
                or facts["width"] <= 0
                or facts["height"] <= 0
                or facts.get("frames") != 1
                or facts.get("animated") is not False
                or entry.get("auxiliary_preservation") is True
            ):
                eligible = False
                break

            fmt = facts["format"]
            if fmt == "JXL" or (fmt == "AVIF" and facts["width"] * facts["height"] > _LARGE_AVIF_PIXELS):
                limit_workers = True
            elif fmt == "JPEG" and entry.get("auxiliary_preservation") is not False:
                # Conservative sequential fallback whenever authoritative JPEG
                # auxiliary classification was not carried from inspection.
                eligible = False
                break

    effective_requested = (
        min(requested, 2) if (eligible and limit_workers) else requested
    )

    budget = derivative_worker_budget(
        change_entries,
        effective_requested if eligible else 1,
    )
    if not eligible and requested > 1:
        budget["reason"] = "Compression path remains sequential"
    budget["requested_workers"] = requested
    workers = budget["workers"]

    try:
        encoder_threads = int(
            os.environ.get(
                "KIMNG_ENCODER_THREADS",
                "2" if workers > 1 else "0",
            )
        )
    except ValueError:
        encoder_threads = 0

    encoder_threads = (
        max(1, min(32, encoder_threads))
        if encoder_threads > 0 and eligible
        else None
    )
    return budget, encoder_threads


def execute_compression(
    approved_plan: dict,
    artifact_cache: ArtifactCache | None = None,
    *,
    progress: Callable[[int, int, str, str], None] | None = None,
    on_item_done: Callable[[CompressionItemResult], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    preset_label: str = "",
    preset_adjusted: bool = False,
    verified_sources: dict[
        str, VerifiedCompressionSource
    ] | None = None,
    expected_targets: dict[str, str] | None = None,
) -> CompressionBatchResult:
    """Execute one exact, verified Compression plan headlessly.

    Never launches dialogs, allocates new filenames, changes settings,
    or refreshes source identities.
    """
    from contextvars import copy_context
    from threading import Lock
    from kim_process import (
        cancelled as processing_cancelled,
        encoder_thread_context,
        ordered_inspections,
    )

    if approved_plan.get("operation") != "compress":
        raise ValueError("Expected an approved compression plan")

    policy = approved_plan.get("policy")
    if policy == "overwrite":
        raise ValueError(
            "Overwrite publication is temporarily unavailable pending safe overwrite publication support."
        )
    if policy != "create":
        raise ValueError("Invalid compression plan policy")

    raw_options = approved_plan.get("config", {}).get("options")
    if not isinstance(raw_options, list) or len(raw_options) not in (6, 10):
        raise ValueError("Invalid compression plan options")

    options = CompressionOptions.from_args(*raw_options)
    keys = {fmt: list(options.encoding_key(fmt)) for fmt in ("WEBP", "JXL")}
    for entry in approved_plan["entries"]:
        fmt = entry.get("format")
        if fmt in keys and entry.get("encoding_key") != keys[fmt]:
            raise ValueError("Compression settings differ from the reviewed encoder.")
    if "approved_targets_digest" not in approved_plan:
        raise ValueError("Missing approved output targets; review a fresh Compression plan.")
    if expected_targets is not None:
        from kim_destination import logical_absolute
        active_targets = {
            logical_absolute(entry["source"]): entry["target"]
            for entry in approved_plan["entries"]
            if entry.get("status") != "skip"
        }
        if (
            not isinstance(expected_targets, dict)
            or set(expected_targets) != set(active_targets)
            or any(active_targets[src] != target for src, target in expected_targets.items())
        ):
            raise ValueError("Approved Compression output filename or destination changed.")
    verify_plan(approved_plan)

    entries = list(approved_plan["entries"])
    total = len(entries)
    batch = CompressionBatchResult(policy=policy, options=options)

    def _is_cancelled() -> bool:
        return bool(cancelled is not None and cancelled())

    def _record(item: CompressionItemResult, *, notify: bool = True) -> None:
        batch.results.append(item)
        if item.format_name and item.format_name not in batch.formats_used:
            batch.formats_used.append(item.format_name)
        if item.status == "ok":
            batch.ok += 1
            if item.output_bytes is not None:
                batch.original_bytes += item.original_bytes
                batch.output_bytes += item.output_bytes
                batch.measured += 1
            if item.durability_warning:
                batch.warnings.append(f"{item.target}: {item.durability_warning}")
        elif item.status == "failed":
            batch.failed += 1
        elif item.status == "cancelled":
            batch.cancelled += 1
        elif item.status == "skipped":
            batch.skipped += 1
        if notify and on_item_done is not None:
            on_item_done(item)

    def _finish_cancelled() -> CompressionBatchResult:
        batch.stopped = True
        for remaining in entries:
            _record(
                CompressionItemResult(
                    source=remaining["source"],
                    target=remaining.get("target", ""),
                    status="skipped",
                    unprocessed=True,
                )
            )
        batch.settings_summary = _format_settings_summary(
            options,
            batch.formats_used,
            preset_label=preset_label,
            preset_adjusted=preset_adjusted,
        )
        return batch

    if _is_cancelled():
        return _finish_cancelled()

    try:
        with inspection_context(cancelled=_is_cancelled):
            checkpoint()
            budget, encoder_threads = _compression_concurrency_budget(entries)
            checkpoint()
    except ProcessCancelled:
        return _finish_cancelled()

    workers = budget["workers"]
    publication_lock = Lock()
    serial_progress = progress if workers == 1 else None

    def _execute_entry(
        index: int,
        entry: dict,
        *,
        serial_progress: Callable[[int, int, str, str], None] | None,
        active_cancel: Callable[[], bool],
    ) -> CompressionItemResult:
        source_str = entry["source"]
        target_str = entry.get("target", "")
        source_path = Path(source_str)
        target_path = Path(target_str)

        if serial_progress is not None:
            serial_progress(index, total, source_str, "Inspecting source")

        if entry.get("status") == "skip":
            return CompressionItemResult(
                source=source_str,
                target="",
                status="skipped",
                error=entry.get("skip_reason", ""),
            )

        if entry.get("status") != "change" or not target_str:
            return CompressionItemResult(
                source=source_str,
                target=target_str,
                status="failed",
                error="Entry is not approved for compression",
            )

        expected_token = tuple(entry["identity"][:5])
        original_bytes = int(expected_token[2])
        source_mode = stat.S_IMODE(int(entry["identity"][5]))
        published = None
        coder = ""

        try:
            with inspection_context(
                progress=(
                    (lambda msg, idx=index, src=source_str: serial_progress(idx, total, src, msg))
                    if serial_progress is not None
                    else None
                ),
                cancelled=active_cancel,
            ), encoder_thread_context(encoder_threads), ExitStack() as staging:
                verify_entry(entry)
                checkpoint()

                verified = (
                    verified_sources.get(
                        str(source_path.absolute())
                    )
                    if verified_sources is not None
                    else None
                )

                if verified is not None:
                    coder, width, height = verified.validate(
                        source_path, expected_token
                    )
                else:
                    coder, width, height = (
                        check_compression_eligibility(
                            source_path, expected_token
                        )
                    )

                verify_entry(entry)
                checkpoint()

                physical_parent = target_path.parent.resolve(strict=True)
                stage_dir = staging.enter_context(
                    private_stage_workspace(physical_parent)
                )
                stage_path = stage_dir / _stage_filename(target_path)

                used_artifact = False
                if artifact_cache is not None and coder != "JXL":
                    report_stage("Checking verified preview artifact")
                    # Invalid/corrupt artifacts raise ValueError and fail closed.
                    # Only False (missing artifact) falls through to normal encoding.
                    used_artifact = artifact_cache.stage(
                        source_path, expected_token, options, stage_path,
                        coder=coder,
                    )

                if not used_artifact:
                    report_stage("Compressing image")
                    encode_compression_image(
                        source_path, expected_token, coder, options, stage_path
                    )

                report_stage("Verifying output")
                if coder != "JXL":  # Reference encoder already verified private output.
                    verify_encoded_still_image(stage_path, coder, width, height)

                if coder == "WEBP":
                    from kim_image_encoding import inspect_protected_icc, verify_webp_samples
                    verify_webp_samples(source_path, expected_token, stage_path,
                                        options.webp_mode, options.webp_quality)
                    if inspect_protected_icc(source_path, expected_token) != inspect_protected_icc(
                            stage_path, source_token(stage_path.lstat())):
                        raise ValueError("WebP changed the embedded ICC profile.")
                if coder == "JPEG":
                    verify_compression_jpeg_preservation(
                        source_path,
                        expected_token,
                        stage_path,
                        reviewed_entry=entry,
                    )

                os.chmod(stage_path, source_mode)

                # Capture verified staged output size BEFORE publication (R13).
                staged_size = stage_path.stat().st_size

                checkpoint()

                report_stage("Writing / publishing output")
                durability_warning = ""
                with publication_lock:
                    checkpoint()
                    try:
                        if entry.get("publication") != "create":
                            raise ValueError(
                                "Overwrite publication is temporarily unavailable pending safe overwrite publication support."
                            )
                        publish_reviewed_derivative(entry, stage_path)
                    except PostPublicationDurabilityError as exc:
                        # Publication already succeeded irreversibly; record as committed with warning (R11).
                        durability_warning = str(exc)

                published = CompressionItemResult(
                    source=source_str,
                    target=target_str,
                    status="ok",
                    format_name=coder,
                    original_bytes=original_bytes,
                    output_bytes=staged_size,
                    used_artifact=used_artifact,
                    durability_warning=durability_warning,
                )

        except ProcessCancelled:
            if published is not None:
                return published
            return CompressionItemResult(
                source=source_str,
                target=target_str,
                status="cancelled",
                format_name=coder,
            )
        except Exception as exc:
            if published is None:
                if active_cancel():
                    return CompressionItemResult(
                        source=source_str,
                        target=target_str,
                        status="cancelled",
                        format_name=coder,
                    )
                return CompressionItemResult(
                    source=source_str,
                    target=target_str,
                    status="failed",
                    format_name=coder,
                    error=str(exc),
                )
            warning = f"Output published, but stage cleanup failed: {exc}"
            return replace(
                published,
                durability_warning="\n".join(
                    filter(None, (published.durability_warning, warning))
                ),
            )
        return published

    if workers > 1 and progress is not None:
        progress(
            0,
            total,
            "",
            f"Compressing images concurrently ({workers} workers)",
        )

    def _worker_task(item: tuple[int, dict]) -> tuple[int, CompressionItemResult]:
        index, entry = item
        parent_context = copy_context()

        def _active_cancel() -> bool:
            return bool(parent_context.run(processing_cancelled))

        return index, _execute_entry(
            index,
            entry,
            serial_progress=serial_progress,
            active_cancel=_active_cancel,
        )

    indexed_results: dict[int, CompressionItemResult] = {}

    with inspection_context(cancelled=_is_cancelled):
        with ordered_inspections(
            _worker_task,
            enumerate(entries, start=1),
            workers=workers,
            settle_started=True,
            completion_order=workers > 1,
            span_name="execution.worker",
        ) as outcomes:
            for index, outcome in outcomes:
                indexed_results[index] = outcome
                if outcome.status == "cancelled":
                    batch.stopped = True
                if workers > 1 and progress is not None:
                    progress(
                        len(indexed_results),
                        total,
                        "",
                        f"Compressing images concurrently ({workers} workers)",
                    )
                if on_item_done is not None:
                    on_item_done(outcome)

    if len(indexed_results) < total and _is_cancelled():
        batch.stopped = True

    for index, entry in enumerate(entries, start=1):
        if index in indexed_results:
            _record(indexed_results[index], notify=False)
        else:
            skipped = CompressionItemResult(
                source=entry["source"],
                target=entry.get("target", ""),
                status="skipped",
                error=entry.get("skip_reason", "") if entry.get("status") == "skip" else "",
                unprocessed=True,
            )
            _record(skipped, notify=True)

    batch.settings_summary = _format_settings_summary(
        options,
        batch.formats_used,
        preset_label=preset_label,
        preset_adjusted=preset_adjusted,
    )
    return batch
