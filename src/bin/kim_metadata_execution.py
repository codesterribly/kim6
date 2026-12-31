"""Protected staging, verification and execution for reviewed metadata actions."""
import os
from pathlib import Path
import re
import stat

from kim_file_copy import _preserve_attributes, stage_verified_copy
from kim_metadata_publication import replace_reviewed_original
from kim_destination import (
    PostPublicationDurabilityError, publish_reviewed_derivative, verify_entry,
)
from kim_plan_validation import verify_plan
from kim_process import (
    ProcessCancelled, inspection_context, private_stage_workspace,
    run_process, source_token, stage,
    trace_clock, trace_count, trace_interval,
)
from kim_trace import phase_scope

_IMAGE_RECORD = r"%m %w %h %[orientation] %[colorspace] %[gamma] %g %T %D %#\n"
_PROFILE_VALUE = re.compile(r"base64:[A-Za-z0-9+/=]+|-")


def _qualified_exact_exif_tags():
    from kim_metadata_execution_plan import QUALIFIED_EXACT_EXIF_TAGS

    return QUALIFIED_EXACT_EXIF_TAGS


def checked_metadata_tool(arguments, *, reject_diagnostics=False, allowed_diagnostics=()):
    result = run_process(arguments, timeout=180)
    detail = result.stderr.decode("utf-8", errors="replace").strip()
    unexpected = '\n'.join(line for line in detail.splitlines() if line not in allowed_diagnostics)
    if result.returncode or (reject_diagnostics and unexpected):
        raise ValueError(detail[:1000] or f"{arguments[0]} could not complete the metadata operation.")
    return result.stdout


def _native_quantum_supported():
    from kim_image_encoding import magick_native_quantum_supported

    return magick_native_quantum_supported()


def _native_pixel_fingerprint(path):
    """Hash qualified native quantum channels with bounded memory."""
    from kim_image_encoding import inspect_image_source

    path = Path(path)
    expected = source_token(path.lstat())
    fields = (
        r"%m|%w|%h|%[orientation]|"
        r"%[colorspace]|%[gamma]|%g|%T|%D|"
        r"%[channels]|%z|%A\n"
    )

    # These coders have qualified header inventories. Use them only to
    # select the raw exporter. Its full decode must reproduce every record.
    if path.suffix.lower() in {".jpg", ".jpeg", ".jpe", ".png", ".tif", ".tiff", ".webp"}:
        header_started = trace_clock()
        try:
            header = inspect_image_source(path, expected, fields=fields, timeout=180)
        finally:
            trace_interval("fingerprint.native.header", header_started, detail=False)
        if (not header.returncode and not header.stderr.strip()
                and header.stdout.partition(b"|")[0] in {b"JPEG", b"PNG", b"TIFF", b"WEBP"}):
            trace_count("fingerprint.native.header_fast_path")
            result = _export_fingerprint(path, expected, header.stdout, fields)
            if result is not None:
                return result

    trace_count("fingerprint.native.header_fallback")
    fallback_started = trace_clock()
    try:
        observation = inspect_image_source(
            path, expected, fields=fields, full_decode=True, timeout=180,
        )
    finally:
        trace_interval("fingerprint.native.fallback_decode", fallback_started, detail=False)
    if observation.returncode or observation.stderr.strip():
        raise ValueError(
            observation.stderr.decode(errors="replace")[:1000]
            or "Could not verify decoded image content."
        )

    return _export_fingerprint(path, expected, observation.stdout)


def _export_fingerprint(path, expected, inventory, confirm_fields=None):
    import hashlib
    from threading import Thread
    from kim_image_encoding import _run_raster_process
    from kim_process import open_inspection_fd, checkpoint

    records = inventory.decode("ascii").splitlines()

    if not records:
        raise ValueError("Empty decoded image inventory.")

    maps = {
        "gray": ("gray", 1),
        "graya": ("graya", 2),
        "rgb": ("rgb", 3),
        "srgb": ("rgb", 3),
        "rgba": ("rgba", 4),
        "srgba": ("rgba", 4),
        "cmyk": ("cmyk", 4),
        "cmyka": ("cmyka", 5),
    }

    layouts = set()
    coders = set()
    expected_bytes = 0

    for record in records:
        parts = record.split("|")

        if len(parts) != 12:
            return None

        channels = parts[9].lower().split()

        if not channels or channels[0] not in maps:
            return None

        layout, count = maps[channels[0]]

        if (
            len(channels) != 2
            or channels[1] != f"{count}.0"
        ):
            return None

        width, height = int(parts[1]), int(parts[2])

        if width <= 0 or height <= 0:
            raise ValueError("Invalid decoded dimensions.")

        coders.add(parts[0])
        layouts.add(layout)

        expected_bytes += width * height * count * 2

    if len(layouts) != 1 or len(coders) != 1:
        return None

    layout = layouts.pop()
    coder = coders.pop()

    digest = hashlib.sha256(inventory)
    reader, writer = os.pipe()
    observed = {"bytes": 0, "error": None, "matching_inventory": True}

    def consume():
        try:
            with os.fdopen(reader, "rb") as stream:
                if confirm_fields:
                    # The blank line also catches extra decoded frame records.
                    observed["matching_inventory"] = (
                        stream.read(len(inventory)) == inventory and stream.read(1) == b"\n"
                    )
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                    observed["bytes"] += len(chunk)
        except Exception as exc:
            observed["error"] = exc

    thread = Thread(target=consume)
    thread.start()
    export_started = trace_clock()

    try:
        checkpoint()

        with os.fdopen(
            open_inspection_fd(path), "rb"
        ) as stream:
            if source_token(os.fstat(stream.fileno())) != expected:
                raise ValueError("Image changed before pixel export.")

            prefix = []
            if confirm_fields:
                prefix = ["-format", confirm_fields, "-write", "info:-", "-print", r"\n"]
            result = _run_raster_process(
                [
                    "magick", "-regard-warnings", "-", *prefix,
                    "-depth", "16",
                    "-endian", "MSB",
                    layout + ":-",
                ],
                stdin=stream,
                stdout=writer,
                timeout=180,
            )

            if source_token(os.fstat(stream.fileno())) != expected:
                raise ValueError("Image changed during pixel export.")

    finally:
        os.close(writer)
        thread.join()
        trace_interval("fingerprint.native.export", export_started, detail=False)

    if observed["error"]:
        raise observed["error"]

    if source_token(path.lstat()) != expected:
        raise ValueError("Image changed during fingerprint verification.")

    checkpoint()

    if confirm_fields and (
        not observed["matching_inventory"] or result.returncode or result.stderr.strip()
    ):
        # The header suggested an export that could not be confirmed.
        # Repeat the original strict qualification with the same identity.
        return None
    if result.returncode or result.stderr.strip():
        raise ValueError(
            result.stderr.decode(errors="replace")[:1000]
            or "Could not export decoded pixel channels."
        )

    if observed["bytes"] != expected_bytes:
        raise ValueError("Decoded pixel byte count differs.")

    return (
        coder.encode("ascii")
        + b" native-sha256:"
        + digest.hexdigest().encode("ascii")
        + b"\n"
    )


def image_fingerprint(path):
    from kim_image_encoding import (
        protected_jxl_signature,
        decode_reference_jxl,
    )

    path = Path(path)

    if protected_jxl_signature(
        path, source_token(path.lstat())
    ):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory(
            prefix="kimng-jxl-fingerprint-"
        ) as directory:
            raster = Path(directory) / "decoded.png"

            decode_reference_jxl(
                path,
                source_token(path.lstat()),
                raster,
                180,
            )

            fingerprint = image_fingerprint(raster)

            return b"JXL " + fingerprint

    if _native_quantum_supported():
        result = _native_pixel_fingerprint(path)

        if result is not None:
            return result

    return _legacy_image_fingerprint(path)


def _legacy_image_fingerprint(path):
    from kim_image_encoding import inspect_image_source

    path = Path(path)

    observation = inspect_image_source(
        path,
        source_token(path.lstat()),
        fields=_IMAGE_RECORD,
        full_decode=True,
        timeout=180,
    )

    if observation.returncode:
        detail = observation.stderr.decode(
            "utf-8", errors="replace"
        ).strip()

        raise ValueError(
            detail[:1000]
            or "Could not verify decoded image content."
        )

    result = observation.stdout
    if not result.strip():
        raise ValueError("Could not verify decoded image content.")
    return result


def _observed_color_profiles(fields):
    profiles = [
        (tag, value)
        for tag, value in fields
        if tag.split(":")[-1] == "ICC_Profile"
    ]

    if any(
        not isinstance(value, str)
        or not _PROFILE_VALUE.fullmatch(value)
        for _, value in profiles
    ):
        raise ValueError(
            "Could not verify all embedded color profiles."
        )

    return sorted(profiles)


_GOPRO_OPAQUE_MAKERNOTE_WARNINGS = frozenset((
    "[minor] Unrecognized MakerNotes",
    "Error rebuilding maker notes (may be corrupt)",
))


def qualified_gopro_read_warnings(warnings):
    return bool(warnings) and all(
        warning in _GOPRO_OPAQUE_MAKERNOTE_WARNINGS
        for warning in warnings
    )


def color_profiles(path, *, opaque_gopro=False, opaque_dji=False):
    from kim_metadata_reader import embedded_fields

    warnings = [] if (opaque_gopro or opaque_dji) else None

    profiles = _observed_color_profiles(embedded_fields(
        path, ["-b", "-ICC_Profile"],
        warnings=warnings,
        staged_output=(
            Path(path).name.startswith("output.")
            and Path(path).parent.name.startswith(".kimng-stage.")
        )
    ))

    if warnings:
        allowed_gopro = opaque_gopro and qualified_gopro_read_warnings(warnings)
        allowed_dji = opaque_dji and all(
            w.startswith("[minor] Possibly incorrect maker notes offsets")
            for w in warnings
        )
        if not (allowed_gopro or allowed_dji):
            raise ValueError(
                "Metadata inspection warning: " + "; ".join(warnings)
            )

    return profiles


def jpeg_preservation_data(path):
    from kim_jpeg_gainmap import protected_read

    return protected_read(path)


def is_jpeg_thumbnail_offset(key):
    parts = key.split(":")

    return (
        parts[-1] == "ThumbnailOffset"
        and "IFD1" in parts[:-1]
        and (
            "JPEG-APP1-IFD1" in parts[:-1]
            or parts[:2] == ["EXIF", "IFD1"]
        )
    )


def verify_thumbnail_relocation(before, after):
    from kim_jpeg_webp_metadata import verify_exif_jpeg_thumbnail

    verify_exif_jpeg_thumbnail(
        jpeg_preservation_data(before),
        jpeg_preservation_data(after),
    )


def qualify_gopro_source(path, *, data=None):
    from kim_jpeg_gainmap import (
        scan, locate, inspect_gopro_thumbnail_mpf,
    )

    if data is None:
        data = jpeg_preservation_data(path)
    end, segments = scan(data)

    if end == len(data):
        return None

    if locate(data, segments, 0xe2, b'MPF\x00') is None:
        return None

    if not any(
        s.marker == 0xe6
        and data[s.payload:s.end].startswith(b'GoPro\x00DEVC')
        for s in segments
    ):
        return None

    return inspect_gopro_thumbnail_mpf(data)


def normalize_staged_gopro_mpf(snapshot, output):
    """Normalize only an already qualified GoPro derivative."""
    from kim_jpeg_gainmap import normalize_gopro_thumbnail_mpf
    from kim_jpeg_webp_metadata import verify_gopro_metadata_edit

    if qualify_gopro_source(snapshot) is None:
        return False

    original = jpeg_preservation_data(snapshot)
    staged = jpeg_preservation_data(output)

    normalized = normalize_gopro_thumbnail_mpf(staged)

    # Validate the complete candidate before writing anything.
    verify_gopro_metadata_edit(original, normalized)

    if normalized != staged:
        # Only the existing private staged file may be modified.
        output = Path(output)

        with output.open("r+b") as stream:
            stream.write(normalized)
            stream.truncate()

    return True


def verify_descriptive_sef_metadata(before, after):
    """Verify a metadata-only edit of qualified descriptive SEF."""
    from kim_jpeg_gainmap import scan
    from kim_samsung_sef import qualify_descriptive_sef_data
    from kim_jpeg_webp_metadata import verify_selective

    original_end, original_segments = scan(before)

    if original_end == len(before) or not before.endswith(b"SEFT"):
        return False

    original_suffix = qualify_descriptive_sef_data(
        before,
        end=original_end,
        segments=original_segments,
    )

    if not original_suffix:
        return False

    updated_end, updated_segments = scan(after)

    updated_suffix = qualify_descriptive_sef_data(
        after,
        end=updated_end,
        segments=updated_segments,
    )

    if original_suffix != updated_suffix:
        raise ValueError(
            "Samsung descriptive SEF payload changed."
        )

    def protected_app_segments(data, segments):
        # Preserve opaque application data independently of
        # the editable EXIF, IPTC and XMP representations.
        return [
            (segment.marker, data[segment.payload:segment.end])
            for segment in segments
            if segment.marker in (
                0xe3, 0xe4, 0xe5, 0xe6, 0xe7,
                0xe8, 0xe9, 0xea, 0xeb, 0xec, 0xef,
            )
        ]

    if protected_app_segments(
        before, original_segments
    ) != protected_app_segments(
        after, updated_segments
    ):
        raise ValueError(
            "Opaque JPEG application metadata changed."
        )

    verify_selective(
        before[:original_end],
        after[:updated_end],
        "jpeg",
    )

    return True


def qualify_gps_credentials(entry, policy):
    """Record required credential removal before final review."""
    from kim_jpeg_descriptive import (
        descriptive_reference, CREDENTIAL_DISCLOSURE,
    )
    from kim_process import identity

    source = entry["source"]

    if identity(source) != entry["identity"]:
        raise ValueError("GPS source changed before credential inspection.")

    data = jpeg_preservation_data(source)
    _, removed, _ = descriptive_reference(data, gps=True)

    if identity(source) != entry["identity"]:
        raise ValueError("GPS source changed during credential inspection.")

    entry["c2pa_removed"] = bool(removed)

    if removed:
        if policy != "create":
            raise ValueError(
                "GPS changes requiring Content Credentials removal "
                "must create a separate image."
            )

        entry["warnings"].append(CREDENTIAL_DISCLOSURE)
        entry["rows"].append([
            Path(source).name,
            "C2PA Content Credentials",
            "Present",
            "Remove from new image",
            CREDENTIAL_DISCLOSURE,
        ])


def gps_unsigned_reference(snapshot, reference, entry):
    """Materialize only the credential removal authorized by review."""
    from kim_jpeg_descriptive import descriptive_reference
    from kim_jpeg_gainmap import scan, payload, _is_c2pa_app11
    from kim_jpeg_webp_metadata import selective_jpeg_core

    data = jpeg_preservation_data(snapshot)
    unsigned, removed, qualified = descriptive_reference(
        data, gps=True
    )

    if bool(removed) != entry.get("c2pa_removed", False):
        raise ValueError(
            "GPS credential removal differs from the approved review."
        )

    if not removed:
        return Path(snapshot)

    if entry["publication"] != "create":
        raise ValueError(
            "Content Credentials removal requires create-only publication."
        )

    original_end, _ = scan(data)

    if selective_jpeg_core(
        data[:original_end]
    ) != selective_jpeg_core(unsigned[:qualified.end]):
        raise ValueError(
            "Credential removal changed encoded image or color data."
        )

    if data[original_end:] != unsigned[qualified.end:]:
        raise ValueError(
            "Credential removal changed auxiliary resources."
        )

    if any(
        segment.marker == 0xeb
        and _is_c2pa_app11(payload(unsigned, segment))
        for segment in qualified.segments
    ):
        raise ValueError("Content Credentials remain in the reference.")

    reference = Path(reference)

    with reference.open("xb") as stream:
        stream.write(unsigned)

    return reference


def normalize_staged_gps_mpf(reference, output):
    """Relocate MPF references after verified GPS staging."""
    from kim_jpeg_descriptive import (
        inspect, relocate_mpf, verify_gps,
    )
    from kim_jpeg_gainmap import scan

    source = jpeg_preservation_data(reference)
    qualified = inspect(source, gps=True)

    if not qualified.index:
        return False

    staged = jpeg_preservation_data(output)
    staged_end, _ = scan(staged)

    if qualified.kind != 'dji' and source[qualified.end:] != staged[staged_end:]:
        raise ValueError("GPS staging changed JPEG auxiliary bytes.")

    normalized = relocate_mpf(staged, qualified, source_data=source)

    verify_gps(source, normalized)

    if normalized == staged:
        return False

    Path(output).write_bytes(normalized)
    return True


def remove_staged_samsung_mcc(reference, output):
    """Strip MCC_Data from a qualified descriptive SEF trailer after GPS staging."""
    from kim_jpeg_gainmap import scan
    from kim_samsung_sef import (
        descriptive_sef_without_mcc,
        restore_descriptive_sef,
    )

    source = jpeg_preservation_data(reference)
    staged = jpeg_preservation_data(output)
    orig_end, _ = scan(source)
    staged_end, _ = scan(staged)

    expected_suffix = descriptive_sef_without_mcc(source, jpeg_end=orig_end)
    rebuilt = restore_descriptive_sef(
        staged[:staged_end],
        expected_suffix,
        allow_mcc_removed=True,
    )
    if rebuilt == staged:
        return False
    Path(output).write_bytes(rebuilt)
    return True


def strip_staged_dji_xmp_location(output):
    """Remove recognized DJI location attributes in-place from staged APP1 XMP."""
    from kim_jpeg_descriptive import strip_dji_xmp_location_inplace

    staged = jpeg_preservation_data(output)
    rebuilt, removed = strip_dji_xmp_location_inplace(staged)
    if not removed:
        return []
    Path(output).write_bytes(rebuilt)
    return removed


class JPEGMetadataVerification:
    """Transaction-local verification of private staged JPEGs."""

    def __init__(self, before, after, *, descriptive_edits=None,
                 gps=False, allow_mcc_removed=False):
        self.descriptive_edits = descriptive_edits
        self.gps = gps
        self.allow_mcc_removed = allow_mcc_removed
        self._xmp_observations = None
        self.mpf_relocations = {}
        self.before = Path(before)
        self.after = Path(after)

        self.before_identity = source_token(
            self.before.lstat()
        )
        self.after_identity = source_token(
            self.after.lstat()
        )

        self.original = jpeg_preservation_data(self.before)
        self.updated = jpeg_preservation_data(self.after)

        self.descriptive_sef = False
        self.encoded_verified = False
        self.thumbnail_verified = False

        self.check_identity()

    def check_identity(self):
        if (
            source_token(self.before.lstat())
            != self.before_identity
            or source_token(self.after.lstat())
            != self.after_identity
        ):
            raise ValueError(
                'Private JPEG changed during verification.'
            )

    def verify_encoded(self):
        from kim_jpeg_webp_metadata import (
            verify_selective,
            verify_gopro_metadata_edit,
        )

        self.check_identity()

        if self.encoded_verified:
            return

        if self.gps:
            from kim_jpeg_descriptive import verify_gps

            self.mpf_relocations = verify_gps(
                self.original, self.updated,
                allow_mcc_removed=self.allow_mcc_removed,
            )
            if self.allow_mcc_removed:
                self.descriptive_sef = True
        elif self.descriptive_edits is not None:
            from kim_jpeg_descriptive import verify

            self.descriptive_sef, self.mpf_relocations = verify(
                self.original, self.updated, self.descriptive_edits,
            )
        elif qualify_gopro_source(
            self.before, data=self.original
        ) is not None:
            verify_gopro_metadata_edit(
                self.original, self.updated
            )
        else:
            self.descriptive_sef = (
                verify_descriptive_sef_metadata(
                    self.original, self.updated
                )
            )

            if not self.descriptive_sef:
                verify_selective(
                    self.original,
                    self.updated,
                    'jpeg',
                )

        self.check_identity()
        self.encoded_verified = True

    def verified_xmp_observations(self):
        """Return independently validated structural XMP observations."""
        from kim_jpeg_gainmap import (
            scan, locate, payload, XMP, XMPMETA, xml_root,
            _validate_extended_xmp, extended_xmp_guid,
        )

        self.check_identity()

        if self._xmp_observations is None:
            observations = []

            for data in (self.original, self.updated):
                _, segments = scan(data)
                packet = payload(
                    data, locate(data, segments, 0xe1, XMP), XMP
                )
                extension = _validate_extended_xmp(data, segments)
                guid = None
                toolkit = None

                if packet:
                    toolkit = xml_root(packet).get(
                        XMPMETA + "xmptk"
                    )

                    if b"HasExtendedXMP" in packet:
                        if extension is None:
                            raise ValueError(
                                "Missing referenced Extended XMP."
                            )
                        guid = extended_xmp_guid(packet).decode("ascii")

                observations.append((guid, toolkit))

            self._xmp_observations = tuple(observations)

        self.check_identity()
        return self._xmp_observations

    def permits_xmp_bookkeeping(self, key, previous, current):
        """Permit only exact, independently observed packet bookkeeping."""
        if not self.gps:
            return False

        parts = key.split(":")
        name = parts[-1]

        is_guid = (
            name == "HasExtendedXMP"
            and "XMP-xmpNote" in parts[:-1]
        )
        is_toolkit = (
            name == "XMPToolkit"
            and "XMP-x" in parts[:-1]
        )

        if not (is_guid or is_toolkit):
            return False

        def singleton(value):
            if isinstance(value, list):
                return value[0] if len(value) == 1 else None
            return value

        old = singleton(previous)
        new = singleton(current)

        if not isinstance(old, str) or not isinstance(new, str):
            return False

        original, updated = self.verified_xmp_observations()

        if is_guid:
            return (
                original[0] is not None
                and updated[0] is not None
                and old.upper() == original[0]
                and new.upper() == updated[0]
            )

        return (
            old == original[1]
            and new == updated[1]
            and re.fullmatch(
                r"Image::ExifTool [0-9]+(?:[.][0-9]+)+",
                new,
            ) is not None
        )

    def verify_thumbnail(self, *, allow_dji_padded=False):
        from kim_jpeg_webp_metadata import (
            verify_exif_jpeg_thumbnail,
        )

        self.check_identity()

        if self.gps and not allow_dji_padded:
            from kim_jpeg_gainmap import inspect_dependent_thumbnail_mpf

            try:
                original = inspect_dependent_thumbnail_mpf(self.original)
                updated = inspect_dependent_thumbnail_mpf(self.updated)
            except (ValueError, OSError):
                pass
            else:
                qualified_dji_thumbnail = (
                    original.get("camera") == "dji"
                    and updated.get("camera") == "dji"
                )
                if qualified_dji_thumbnail:
                    self.verify_encoded()
                    allow_dji_padded = True

        if not self.thumbnail_verified:
            verify_exif_jpeg_thumbnail(
                self.original, self.updated,
                allow_dji_padded=allow_dji_padded,
            )
            self.check_identity()
            self.thumbnail_verified = True


def verify_encoded_data(before, after, coder):
    from kim_jpeg_gainmap import protected_read

    if coder in ("JPEG", "WEBP"):
        from kim_jpeg_webp_metadata import verify_selective

        if coder == "JPEG":
            JPEGMetadataVerification(
                before, after
            ).verify_encoded()
        else:
            verify_selective(
                protected_read(before), protected_read(after), "webp"
            )
    elif coder in ("PNG", "APNG"):
        from kim_png_metadata import IMAGE, PRESENTATION, selected_chunks

        kinds = IMAGE | PRESENTATION
        if selected_chunks(protected_read(before), kinds) != selected_chunks(protected_read(after), kinds):
            raise ValueError("Encoded PNG image, animation or presentation chunks changed.")
    elif coder == "TIFF":
        from kim_tiff_verify import encoded_payloads

        if encoded_payloads(before) != encoded_payloads(after):
            raise ValueError("Compressed TIFF image data changed.")
    elif coder in ("HEIC", "HEIF", "AVIF"):
        from kim_isobmff_verify import verify

        verify(protected_read(before), protected_read(after),
               "avif" if coder == "AVIF" else "heif")
    else:
        raise ValueError(f"No encoded-content verifier is available for {coder}.")


# ExifTool writes these language alternatives explicitly,
# but reports their default-language observations without
# the x-default suffix.
_XMP_DEFAULT_LANGUAGE_FIELDS = frozenset({
    'XMP-dc:Rights',
    'XMP-xmpRights:UsageTerms',
    'XMP-dc:Title',
    'XMP-dc:Description',
})


def metadata_assignment_target(field):
    if field in _XMP_DEFAULT_LANGUAGE_FIELDS:
        return field + '-x-default'
    return field


def metadata_assignment_observation(field):
    if field.endswith('-x-default'):
        base = field[:-len('-x-default')]
        if base in _XMP_DEFAULT_LANGUAGE_FIELDS:
            return base
    return field


_LIST_METADATA_FIELDS = frozenset({
    'XMP-dc:Creator',
    'XMP-dc:Subject',
    'IPTC:By-line',
    'IPTC:Keywords',
})


def metadata_values(value):
    """Return literal values without splitting or interpreting text."""
    return value if isinstance(value, tuple) else (value,)


def reviewed_metadata_assignments(assignments, *, removal=False):
    """Validate literal assignments and normalize language targets."""
    edits = {}

    for assignment in assignments:
        if isinstance(assignment, str):
            name, separator, value = assignment.partition('=')

            if (
                not separator
                or not name.startswith('-')
                or len(name) < 2
            ):
                raise ValueError('Invalid metadata assignment.')

            field = name[1:]

        elif (
            not removal
            and isinstance(assignment, tuple)
            and len(assignment) == 2
        ):
            field, value = assignment
        else:
            raise ValueError('Invalid metadata assignment.')

        if not isinstance(field, str):
            raise ValueError('Invalid metadata assignment target.')

        if isinstance(value, tuple):
            if field not in _LIST_METADATA_FIELDS:
                raise ValueError(
                    'List assignment is not supported for ' + field
                )
            if any(
                not isinstance(item, str) or not item
                or '\x00' in item
                for item in value
            ):
                raise ValueError('Invalid metadata list value.')
        elif not isinstance(value, str) or '\x00' in value:
            raise ValueError('Invalid metadata assignment value.')

        if not removal:
            if not re.fullmatch(
                r'[A-Za-z0-9_-]+(?::[A-Za-z0-9_-]+)?',
                field,
            ):
                raise ValueError(
                    'Unsupported metadata assignment: ' + field
                )

            field = metadata_assignment_target(field)

        if field in edits:
            raise ValueError(
                'Duplicate reviewed metadata assignment: ' + field
            )

        edits[field] = value

    return edits


def validate_iptc_encoding(snapshot, edits):
    """Do not introduce ambiguous non-ASCII legacy IPTC."""
    if not any(
        field.startswith('IPTC:')
        and any(not item.isascii() for item in metadata_values(value))
        for field, value in edits.items()
    ):
        return

    from kim_metadata_reader import embedded_fields

    fields = embedded_fields(
        snapshot,
        ['-IPTC:CodedCharacterSet'],
    )

    encodings = [
        value for key, value in fields
        if key.split(':')[-1] == 'CodedCharacterSet'
    ]

    if encodings != ['UTF8']:
        raise ValueError(
            'Non-ASCII IPTC requires an existing, '
            'unambiguous UTF-8 encoding. '
            'The existing IPTC record was not modified.'
        )


def qualified_dji_gps_padding_warning(warnings, verification):
    """Accept the DJI padding advisory only for verified GPS edits."""
    if not warnings or verification is None or not verification.gps:
        return False

    from kim_jpeg_gainmap import inspect_dependent_thumbnail_mpf
    from kim_metadata_reader import auxiliary_metadata_diagnostic

    has_padding = any(w == "[minor] Unknown APP8 'PADDING' segment" for w in warnings)
    has_offset = any(
        auxiliary_metadata_diagnostic(w) == "makernotes_offsets" for w in warnings
    )
    if not (has_padding or has_offset):
        return False
    if any(
        w != "[minor] Unknown APP8 'PADDING' segment"
        and auxiliary_metadata_diagnostic(w) != "makernotes_offsets"
        for w in warnings
    ):
        return False

    try:
        original = inspect_dependent_thumbnail_mpf(verification.original)
        updated = inspect_dependent_thumbnail_mpf(verification.updated)
    except (ValueError, OSError):
        return False

    if original.get("camera") != "dji" or updated.get("camera") != "dji":
        return False

    verification.verify_encoded()
    if has_offset and not verified_dji_gps_makernote_relocation(verification):
        return False
    return True


def verified_dji_gps_makernote_relocation(verification):
    """Verify the single relocated DJI MakerNotes offset in a GPS edit."""
    if verification is None or not verification.gps:
        return False

    from kim_jpeg_gainmap import inspect_dependent_thumbnail_mpf
    from kim_process import open_inspection_fd, run_bounded_process

    try:
        original = inspect_dependent_thumbnail_mpf(verification.original)
        updated = inspect_dependent_thumbnail_mpf(verification.updated)
    except (ValueError, OSError):
        return False

    if original.get("camera") != "dji" or updated.get("camera") != "dji":
        return False

    verification.verify_encoded()

    def read_makernotes(path):
        fd = open_inspection_fd(path)
        try:
            result = run_bounded_process(
                ["exiftool", "-b", "-MakerNotes", "--", "-"],
                stdin=fd, limit=1024 * 1024, timeout=60,
            )
        finally:
            os.close(fd)
        if result.returncode:
            raise ValueError("Could not verify DJI MakerNotes.")
        return result.stdout

    verification.check_identity()
    before = read_makernotes(verification.before)
    after = read_makernotes(verification.after)
    verification.check_identity()

    return (
        len(before) == len(after) == 94
        and before[:4] == b"\x03\x00\x02\x10"
        and before[:10] == after[:10]
        and before[14:] == after[14:]
    )


def verify_metadata_scope(
    snapshot, output, assignments, *,
    removal=False, encoded_format='', jpeg_verification=None,
    decoded_only=False, capture_profiles=False,
    allow_dji_xmp_removed=False,
):
    """Compare qualified embedded representations before releasing a private stage."""
    from collections import defaultdict
    from fnmatch import fnmatchcase
    from kim_metadata_reader import embedded_fields

    edits = reviewed_metadata_assignments(
        assignments, removal=removal,
    )

    def inventory(path):
        observed = defaultdict(list)
        warnings = []
        is_output = Path(path) == Path(output)

        tags = ['-api', 'StructFormat=JSONQ',
                '-G0:1:4', '-b', '-u', '-all:all',
                '-XMP:*', '-MakerNotes']
        if capture_profiles:
            tags.append('-ICC_Profile')

        fields = embedded_fields(
            path,
            tags,
            warnings=warnings,
            staged_output=(
                is_output
                and Path(path).parent.name.startswith(".kimng-stage.")
            ),
        )

        if (
            warnings
            and not removal
            and encoded_format == 'JPEG'
            and jpeg_verification is not None
            and qualified_gopro_read_warnings(warnings)
            and qualify_gopro_source(snapshot) is not None
        ):
            jpeg_verification.verify_encoded()

            from kim_jpeg_descriptive import verify

            verify(
                jpeg_preservation_data(snapshot),
                jpeg_preservation_data(output),
                edits,
            )

            # The descriptive verifier compares the opaque EXIF
            # block, proprietary APP6 and secondary JPEG exactly.
            warnings = []

        if encoded_format == 'JPEG' and qualified_dji_gps_padding_warning(
            warnings, jpeg_verification,
        ):
            warnings = []

        if warnings:
            allowed = (
                encoded_format == 'JPEG'
                and all(
                    warning == '[minor] Unknown APP4 segment'
                    for warning in warnings
                )
                and (not removal or jpeg_verification is not None)
            )

            if not allowed:
                raise ValueError(
                    'Metadata inspection warning: '
                    + '; '.join(warnings)
                )

            # An advisory is acceptable only after the shared
            # container verifier establishes preservation.
            if jpeg_verification is not None:
                jpeg_verification.verify_encoded()
                qualified_sef = (
                    jpeg_verification.descriptive_sef
                )
            else:
                qualified_sef = (
                    verify_descriptive_sef_metadata(
                        jpeg_preservation_data(snapshot),
                        jpeg_preservation_data(output),
                    )
                )

            if not qualified_sef:
                raise ValueError(
                    'APP4 metadata advisory requires '
                    'qualified descriptive SEF preservation.'
                )

        profiles = (
            _observed_color_profiles(fields)
            if capture_profiles
            else None
        )

        for key, value in fields:
            parts = key.split(':')
            group, name = parts[0], parts[-1]
            if capture_profiles and name == 'ICC_Profile':
                continue
            if group in ('Composite', 'ExifTool') or parts[:2] == ['File', 'System']:
                continue
            if (encoded_format == 'TIFF' and group == 'EXIF'
                    and name in ('StripOffsets', 'TileOffsets')):
                # The independent TIFF verifier compares the addressed image payloads.
                continue
            if isinstance(value, str) and value.startswith('(Binary data ') and 'extract' in value:
                raise ValueError('Cannot compare the embedded binary value of ' + key)
            # These aggregate container observations describe
            # storage layout, not independent descriptive fields.
            if decoded_only and not removal:
                if (
                    encoded_format in ("HEIC", "HEIF", "AVIF")
                    and key in (
                        "QuickTime:MediaData",
                        "QuickTime:MediaDataSize",
                        "QuickTime:MediaDataOffset",
                    )
                ):
                    continue

                if (
                    encoded_format == "WEBP"
                    and key == "File:FileType"
                    and value in ("WEBP", "Extended WEBP")
                ):
                    value = "WEBP"

            observed[key].append(value)
        if not observed:
            raise ValueError('No embedded metadata inventory was available.')
        return observed, profiles

    def target(key):
        groups = key.split(':')[:-1]
        name = key.rsplit(':', 1)[-1]
        for field in edits:
            observed_field = (
                field if removal
                else metadata_assignment_observation(field)
            )
            group, separator, tag = observed_field.partition(':')
            if not separator:
                group, tag = 'EXIF', group
            if group not in groups:
                continue

            if group == 'EXIF' and not removal:
                ifd = 'IFD0' if tag in ('Artist', 'Copyright', 'ImageDescription', 'ModifyDate') else 'ExifIFD'
                if ifd not in groups:
                    continue
            if tag == 'all' or fnmatchcase(name, tag):
                return field
        return None

    before, source_profiles = inventory(snapshot)
    after, output_profiles = inventory(output)

    # Selective GPS removal targets individual flattened leaves,
    # while the preservation inventory retains structured XMP.
    # Project only explicitly reviewed coordinate removals onto
    # the original structure. Preserve all other values, nesting,
    # ordering and multiplicity.
    if removal:
        structured_paths = {
            'LocationShown': (),
            'LocationCreated': (),
            'Rating': ('RatingRegion',),
        }
        coordinate_names = (
            'GPSLatitude', 'GPSLongitude',
            'GPSAltitude', 'GPSAltitudeRef',
        )
        missing = object()

        def remove_coordinate_leaves(value, path, authorized):
            if isinstance(value, list):
                projected = []
                changed = False
                for item in value:
                    updated, item_changed = remove_coordinate_leaves(
                        item, path, authorized,
                    )
                    changed |= item_changed
                    if updated is not missing:
                        projected.append(updated)
                if changed and not projected:
                    return missing, True
                return projected, changed

            if not isinstance(value, dict):
                return value, False

            projected = dict(value)
            changed = False

            if path:
                child = path[0]
                if child in value:
                    updated, changed = remove_coordinate_leaves(
                        value[child], path[1:], authorized,
                    )
                    if changed:
                        if updated is missing:
                            projected.pop(child)
                        else:
                            projected[child] = updated
            else:
                for name in authorized:
                    if name in projected:
                        projected.pop(name)
                        changed = True

            if changed and not projected:
                return missing, True
            return projected, changed

        for key, values in list(before.items()):
            parts = key.split(':')
            if parts[:2] != ['XMP', 'XMP-iptcExt']:
                continue

            name = parts[-1]
            if name not in structured_paths:
                continue

            path = structured_paths[name]
            prefix = path[-1] if path else name

            authorized = {
                coordinate
                for coordinate in coordinate_names
                if edits.get(
                    'XMP-iptcExt:' + prefix + coordinate
                ) == ''
            }

            if not authorized:
                continue

            projected, changed = remove_coordinate_leaves(
                values, path, authorized,
            )

            if changed:
                if projected is missing:
                    before.pop(key)
                else:
                    before[key] = projected

                    # Preserve structured values exactly; Family 4 copy
                    # identifiers are handled separately below.

                if name == 'Rating' and projected is missing:
                    # ExifTool assigns Copy1 to the independent XMP-xmp
                    # Rating when the structured IPTC Rating is present.
                    # Removing the latter can remove that observation
                    # suffix without changing the independent rating.
                    # Qualify only this observed transition, never
                    # collapse multiple observations or changed values.
                    rating_key = 'XMP:XMP-xmp:Rating'
                    copied_key = 'XMP:XMP-xmp:Copy1:Rating'

                    def rating_observations(inventory):
                        return [
                            observed
                            for observed in inventory
                            if observed.startswith('XMP:XMP-xmp:')
                            and observed.endswith(':Rating')
                        ]

                    if (
                        rating_observations(before) == [copied_key]
                        and rating_observations(after) == [rating_key]
                        and len(before[copied_key]) == 1
                        and before[copied_key] == after[rating_key]
                    ):
                        before[rating_key] = before.pop(copied_key)

    if encoded_format == 'JPEG':
        for observed in (before, after):
            for name in (
                'ResolutionUnit',
                'XResolution',
                'YResolution',
            ):
                canonical = 'JFIF:' + name
                matches = [
                    key for key in observed
                    if key == canonical
                    or re.fullmatch(
                        r'JFIF:Copy[0-9]+:' + name,
                        key,
                    )
                ]

                if len(matches) == 1:
                    key = matches[0]

                    if key != canonical and len(observed[key]) == 1:
                        observed[canonical] = observed.pop(key)

    creates_exif = (
        not removal
        and encoded_format in ('JPEG', 'PNG', 'WEBP', 'AVIF', 'HEIC')
        and any(
            (assignment.startswith('EXIF:') or assignment in _qualified_exact_exif_tags()) and value
            for assignment, value in edits.items()
        )
        and not any(
            key.startswith('EXIF:')
            for key in before
        )
    )

    # ExifTool initializes mandatory directory fields when
    # creating EXIF. Permit only the observed defaults,
    # including resolution values copied from existing JFIF
    # for JPEG images.
    exif_initialization = {}

    if creates_exif:
        exif_initialization.update({
            'File:ExifByteOrder': [
                'Big-endian (Motorola, MM)'
            ],
            'EXIF:IFD0:YCbCrPositioning': ['Centered'],
        })

        if encoded_format == 'JPEG':
            for name in (
                'ResolutionUnit',
                'XResolution',
                'YResolution',
            ):
                original = before.get('JFIF:' + name)

                if original is not None and len(original) == 1:
                    exif_initialization[
                        'EXIF:IFD0:' + name
                    ] = original

            creates_exif_ifd = any(
                field.startswith('EXIF:')
                and field.split(':', 1)[1] not in (
                    'Artist', 'Copyright', 'ModifyDate',
                )
                and value
                for field, value in edits.items()
            )

            if creates_exif_ifd:
                exif_initialization.update({
                    'EXIF:ExifIFD:ColorSpace': ['Uncalibrated'],
                    'EXIF:ExifIFD:ComponentsConfiguration': [
                        'Y, Cb, Cr, -'
                    ],
                    'EXIF:ExifIFD:ExifVersion': ['0232'],
                })

    # ExifTool family-4 CopyN identifiers distinguish observations
    # with the same tag name, including observations from different
    # namespaces. They are not by themselves evidence of a duplicate
    # within a particular reviewed assignment target.
    #
    # Count every matching observation independently on each side
    # of the transaction. Keep the original fully qualified keys
    # for preservation checks on all untargeted observations.
    def assignment_observations(observed):
        counts = defaultdict(int)
        for key, values in observed.items():
            field = target(key)
            if field is not None:
                counts[field] += len(values)
        return counts

    before_counts = assignment_observations(before)
    after_counts = assignment_observations(after)

    if not removal:
        # An existing encoding marker must not be changed
        # as a side effect of an ordinary metadata edit.
        for field in edits:
            if field == 'IPTC:CodedCharacterSet':
                raise ValueError(
                    'IPTC encoding migration requires '
                    'separate qualification.'
                )

        if any(
            field.startswith('IPTC:')
            and any(not item.isascii() for item in metadata_values(value))
            for field, value in edits.items()
        ):
            for observed in (before, after):
                encodings = [
                    value
                    for key, values in observed.items()
                    if key.split(':')[0] == 'IPTC'
                    and key.split(':')[-1] == 'CodedCharacterSet'
                    for value in values
                ]

                if encodings != ['UTF8']:
                    raise ValueError(
                        'Non-ASCII IPTC encoding is not qualified.'
                    )

    # Removing the final reviewed XMP value can remove
    # the packet's toolkit identifier as well.
    removes_last_xmp = (
        any(
            field.startswith('XMP-') and value == ''
            for field, value in edits.items()
        )
        and not any(
            key.startswith('XMP:')
            for key in after
        )
        and all(
            key == 'XMP:XMP-x:XMPToolkit'
            or (
                target(key) is not None
                and not edits[target(key)]
            )
            for key in before
            if key.startswith('XMP:')
        )
    )

    if not removal:
        for field in edits:
            if before_counts[field] > 1 or after_counts[field] > 1:
                raise ValueError('Ambiguous assignment target: ' + field)

    verified = set()
    for key in before.keys() | after.keys():
        field = target(key)
        if field is None:
            previous = before.get(key)
            current = after.get(key)

            if (
                previous is None
                and key in exif_initialization
                and current == exif_initialization[key]
            ):
                continue

            # Creating the first IPTC application record can
            # introduce its mandatory record-version field.
            # Authorize only this specific structural addition
            # when the reviewed assignments explicitly create
            # IPTC metadata. Never authorize changing or deleting
            # an existing application record version.
            parts = key.split(':')
            creates_iptc = (
                not removal
                and any(
                    assignment.startswith('IPTC:') and value
                    for assignment, value in edits.items()
                )
                and not any(
                    'IPTC' in existing.split(':')[:-1]
                    for existing in before
                )
            )

            if (
                previous is None
                and creates_iptc
                and 'IPTC' in parts[:-1]
                and parts[-1] == 'ApplicationRecordVersion'
                and current in ([4], ['4'])
                and not any(
                    group.startswith('Copy')
                    for group in parts[:-1]
                )
            ):
                continue

            if (
                key == 'XMP:XMP-x:XMPToolkit'
                and previous is not None
                and current is None
                and removes_last_xmp
            ):
                continue

            # Creating the first XMP packet introduces the
            # writer's toolkit identifier. Authorize only this
            # specific structural addition.
            creates_xmp = (
                not removal
                and any(
                    assignment.startswith('XMP-') and value
                    for assignment, value in edits.items()
                )
                and not any(
                    existing.startswith('XMP:')
                    for existing in before
                )
            )

            if (
                key == 'XMP:XMP-x:XMPToolkit'
                and previous is None
                and (creates_xmp or (removal and allow_dji_xmp_removed and encoded_format == 'JPEG' and jpeg_verification is not None))
                and isinstance(current, list)
                and len(current) == 1
                and isinstance(current[0], str)
                and re.fullmatch(
                    r'Image::ExifTool [0-9]+(?:[.][0-9]+)+',
                    current[0],
                )
            ):
                continue

            # CurrentIPTCDigest is calculated by ExifTool from
            # the IPTC record. It is not an embedded digest field.
            # Embedded Photoshop/IPTCDigest representations remain
            # subject to independent preservation verification.
            changes_iptc = any(
                assignment.startswith('IPTC:')
                for assignment in edits
            )

            if key == 'File:CurrentIPTCDigest' and changes_iptc:
                continue

            if previous != current:
                if (key == "EXIF:ExifIFD:MakerNoteDJI"
                        and encoded_format == "JPEG"
                        and verified_dji_gps_makernote_relocation(jpeg_verification)):
                    continue

                if (
                    jpeg_verification is not None
                    and jpeg_verification.permits_xmp_bookkeeping(
                        key, previous, current
                    )
                ):
                    continue

                if jpeg_verification and key in jpeg_verification.mpf_relocations:
                    old, new = jpeg_verification.mpf_relocations[key]
                    if previous in ([old], [str(old)]) and current in ([new], [str(new)]):
                        continue

                if decoded_only and encoded_format == "WEBP":
                    if key == "RIFF:WebP_Flags":
                        if (
                            (previous is None and current == ["XMP"] and creates_xmp)
                            or (previous is None and current == ["EXIF"] and creates_exif and not creates_xmp)
                            or (previous == ["XMP"] and current == ["XMP, EXIF"] and creates_exif)
                            or (previous is None and current == ["XMP, EXIF"] and creates_exif and creates_xmp)
                        ):
                            continue

                    if (
                        key in (
                            "RIFF:Copy1:ImageWidth",
                            "RIFF:Copy1:ImageHeight",
                        )
                        and previous is None
                        and current == before.get(
                            key.replace(":Copy1:", ":")
                        )
                    ):
                        continue

                if (
                    encoded_format == "JPEG"
                    and is_jpeg_thumbnail_offset(key)
                    and previous is not None
                    and current is not None
                    and len(previous) == len(current) == 1
                ):
                    if jpeg_verification is not None:
                        jpeg_verification.verify_thumbnail()
                    else:
                        verify_thumbnail_relocation(
                            snapshot, output
                        )
                    continue

                if (
                    encoded_format == "JPEG"
                    and jpeg_verification is not None
                    and jpeg_verification.allow_mcc_removed
                    and key in (
                        "MakerNotes:Samsung:MCCData",
                        "MakerNotes:Samsung:SamsungTrailer_0x0aa1Name",
                    )
                    and previous is not None
                    and current is None
                ):
                    continue

                if (
                    removal
                    and allow_dji_xmp_removed
                    and encoded_format == "JPEG"
                    and jpeg_verification is not None
                    and key in (
                        "XMP:XMP-drone-dji:GPSLatitude",
                        "XMP:XMP-drone-dji:GPSLongitude",
                        "XMP:XMP-drone-dji:GpsStatus",
                        "XMP:XMP-drone-dji:AltitudeType",
                        "XMP:XMP-drone-dji:AbsoluteAltitude",
                        "XMP:XMP-drone-dji:RelativeAltitude",
                    )
                    and previous is not None
                    and current is None
                ):
                    continue

                raise ValueError('Unapproved embedded metadata change: ' + key)
            continue
        values = after.get(key, [])
        if (
            not removal
            and bool(edits[field])
            and not values
            and before_counts[field] == 1
            and after_counts[field] == 1
        ):
            # The corresponding new observation is verified in
            # its own iteration. This old observation key is no
            # longer emitted by ExifTool.
            continue
        if removal or not edits[field]:
            if values:
                raise ValueError('Reviewed metadata is still present: ' + key)
        else:
            # A scalar edit cannot authorize changes across duplicate instances.
            if (len(before.get(key, [])) > 1
                    or len(values) != 1 or field in verified):
                raise ValueError('Ambiguous assignment target: ' + key)
            actual = values[0]
            expected = edits[field]

            if isinstance(expected, tuple):
                observed_list = (
                    actual if isinstance(actual, list)
                    else [actual]
                )
                matches = (
                    all(isinstance(item, str)
                        for item in observed_list)
                    and tuple(observed_list) == expected
                )
            elif isinstance(actual, (dict, list)):
                matches = actual == [expected]
            else:
                matches = str(actual) == expected
            if not matches:
                raise ValueError(
                    'Unexpected reviewed value: ' + key
                    + '\nExpected: ' + repr(edits[field])
                    + '\nObserved: ' + repr(actual)
                    + '\nOriginal: ' + repr(before.get(key, []))
                )
            verified.add(field)
    if not removal and any(value and field not in verified for field, value in edits.items()):
        raise ValueError('A requested metadata assignment was not verified.')
    return (
        (source_profiles, output_profiles)
        if capture_profiles else None
    )


def write_exiftool(
    snapshot, output, assignments, *, auxiliary=None, removal=False,
    allow_dji_gps_makernote_offset=False,
):
    edits = reviewed_metadata_assignments(assignments, removal=removal)

    if removal:
        from kim_recipe_image import AI_TAGS, GPS_TAGS

        allowed = set(GPS_TAGS) | set(AI_TAGS) | {
            'XMP-iptcExt:DigitalSourceType',
        }
        if not edits or any(
            field not in allowed or value != ''
            for field, value in edits.items()
        ):
            raise ValueError('Invalid reviewed selective removal.')

    if 'IPTC:CodedCharacterSet' in edits:
        raise ValueError(
            'IPTC encoding migration requires separate qualification.'
        )

    validate_iptc_encoding(snapshot, edits)

    assignments = []

    for field, value in edits.items():
        if isinstance(value, tuple):
            assignments.append('-' + field + '=')

            assignments.extend(
                '-' + field + '=' + item
                for item in value
            )
        else:
            assignments.append('-' + field + '=' + value)

    stage_verified_copy(snapshot, output, source_token(snapshot.lstat()))
    mode = stat.S_IMODE(output.stat().st_mode)
    os.chmod(output, mode | stat.S_IWUSR)
    stage("Writing metadata to the private copy")
    if auxiliary is not None:
        from kim_jpeg_descriptive import relocate_mpf, write_primary_xmp
        from kim_jpeg_gainmap import XMP, locate

        data = jpeg_preservation_data(output)
        xmp_args = [arg for arg in assignments if arg.startswith('-XMP-')]
        if xmp_args and locate(data, auxiliary.segments, 0xe1, XMP):
            data = write_primary_xmp(data, auxiliary, xmp_args, output.parent,
                                     checked_metadata_tool)
            output.write_bytes(relocate_mpf(data, auxiliary))
            assignments = [arg for arg in assignments if not arg.startswith('-XMP-')]
        if not assignments:
            return
    # Keep existing mandatory EXIF fields when clearing the last
    # descriptive tag. Verification still checks every untargeted field.
    tool_options = (
        ["-api", "NoMandatory=1"]
        if any(edits.get(tag) == "" for tag in _qualified_exact_exif_tags()) else []
    )
    command = [
        "exiftool", "-overwrite_original_in_place", "-P",
        *tool_options, *assignments, "--", str(output),
    ]
    if removal and allow_dji_gps_makernote_offset:
        from kim_jpeg_gainmap import GainMapError, inspect_dependent_thumbnail_mpf
        from kim_metadata_reader import auxiliary_metadata_diagnostic

        try:
            observed = inspect_dependent_thumbnail_mpf(jpeg_preservation_data(output))
        except (GainMapError, OSError, ValueError):
            observed = {}
        if observed.get("camera") != "dji":
            raise ValueError("DJI MakerNote offset allowance requires a qualified DJI MPF JPEG.")

        result = run_process(command, timeout=180)
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        suffix = f" - {output}"
        unexpected = []
        for line in detail.splitlines():
            if not line.strip():
                continue
            body = line.removeprefix("Warning: ").removesuffix(suffix)
            if (
                line.startswith("Warning: ")
                and line.endswith(suffix)
                and auxiliary_metadata_diagnostic(body) == "makernotes_offsets"
            ):
                continue
            unexpected.append(line)
        if result.returncode or unexpected:
            raise ValueError(detail[:1000] or "exiftool could not complete the metadata operation.")
    else:
        checked_metadata_tool(command, reject_diagnostics=True)
    if auxiliary is not None and auxiliary.index:
        output.write_bytes(relocate_mpf(jpeg_preservation_data(output), auxiliary))


def verify_preservation(
    snapshot, output, pixels, profiles, *,
    encoded_format=None, opaque_gopro=False, opaque_dji=False,
):
    stage("Verifying image and color preservation")
    if opaque_gopro:
        if (qualify_gopro_source(snapshot) is None
                or qualify_gopro_source(output) is None):
            raise ValueError("GoPro structure could not be verified.")
    if opaque_dji:
        from kim_jpeg_gainmap import GainMapError, inspect_dependent_thumbnail_mpf
        try:
            snap_obs = inspect_dependent_thumbnail_mpf(jpeg_preservation_data(snapshot))
            out_obs = inspect_dependent_thumbnail_mpf(jpeg_preservation_data(output))
        except (GainMapError, OSError, ValueError) as exc:
            raise ValueError("DJI structure could not be verified.") from exc
        if snap_obs.get("camera") != "dji" or out_obs.get("camera") != "dji":
            raise ValueError("DJI structure could not be verified.")
    verify_started = trace_clock()
    try:
        with phase_scope("verification"):
            verified_pixels = image_fingerprint(output)
    finally:
        trace_interval("output.verification.fingerprint", verify_started, detail=False)
    if (verified_pixels != pixels
            or color_profiles(output, opaque_gopro=opaque_gopro, opaque_dji=opaque_dji) != profiles):
        raise ValueError("The metadata edit changed decoded pixels or color information.")
    if encoded_format:
        verify_encoded_data(snapshot, output, encoded_format)


def verify_metadata_edit(
    snapshot, output, assignments, pixels, profiles=None, *,
    encoded_format, decoded_only=False, descriptive=False,
):
    """Verify reviewed assignments and image preservation."""
    if decoded_only and encoded_format not in (
        "WEBP", "HEIC", "HEIF", "AVIF", "JXL", "JP2",
    ):
        raise ValueError("Unsupported decoded-only verification format")
    jpeg = None

    if encoded_format == 'JPEG':
        stage("Verifying encoded JPEG preservation")
        jpeg = JPEGMetadataVerification(
            snapshot, output, descriptive_edits=(
                reviewed_metadata_assignments(assignments) if descriptive else None
            ),
        )
        jpeg.verify_encoded()

    stage("Verifying reviewed metadata assignments")
    source_identity = source_token(Path(snapshot).lstat())
    output_identity = source_token(Path(output).lstat())
    source_profiles, output_profiles = verify_metadata_scope(
        snapshot,
        output,
        assignments,
        encoded_format=encoded_format,
        jpeg_verification=jpeg,
        decoded_only=decoded_only,
        capture_profiles=True,
    )

    stage("Verifying decoded image content")

    verify_started = trace_clock()
    try:
        with phase_scope("verification"):
            decoded = image_fingerprint(output)
    finally:
        trace_interval("output.verification.fingerprint", verify_started, detail=False)
    if decoded != pixels:
        raise ValueError(
            "The metadata edit changed decoded image content."
        )

    stage("Verifying embedded color profiles")

    if (
        output_profiles != source_profiles
        or (profiles is not None and source_profiles != profiles)
    ):
        raise ValueError(
            "The metadata edit changed embedded color profiles."
        )

    if jpeg is not None:
        jpeg.check_identity()
    elif not decoded_only:
        stage("Verifying encoded image preservation")
        verify_encoded_data(
            snapshot, output, encoded_format
        )
    if source_token(Path(snapshot).lstat()) != source_identity:
        raise ValueError("Private source changed during verification.")
    if source_token(Path(output).lstat()) != output_identity:
        raise ValueError("Private output changed during verification.")


def execute_staged_metadata(entry, prepare, *, mtime_ns=None, original_update_authorized=False,
                            revalidate=lambda: None):
    """Stage a validated edit or a timestamp-only copy, then publish exactly once."""
    from kim_metadata_reader import owned_metadata_stage

    source, target = Path(entry["source"]), Path(entry["target"])
    revalidate()
    verify_entry(entry)
    before = source.lstat()
    replace = entry["publication"] == "overwrite"
    if replace and (target != source or not original_update_authorized):
        raise ValueError("Original modification requires explicit reviewed authority.")
    if not replace and (entry["publication"] != "create" or target == source):
        raise ValueError("Expected an approved create-only metadata derivative.")

    published = False
    failure = None
    try:
        with private_stage_workspace(target.parent.resolve(strict=True), report_cleanup=True) as workspace:
            try:
                output = workspace / ("output" + source.suffix)
                stage("Preparing protected copy")
                if prepare is None:
                    stage_verified_copy(source, output, source_token(before))
                else:
                    snapshot = workspace / ("source" + source.suffix)
                    stage_verified_copy(source, snapshot, source_token(before))
                    with owned_metadata_stage(workspace):
                        if prepare(snapshot, output) is False:
                            return False
                    with snapshot.open("rb") as original, output.open("rb") as staged:
                        _preserve_attributes(original.fileno(), staged.fileno(), before)
                timestamps = (before.st_atime_ns, before.st_mtime_ns if mtime_ns is None else mtime_ns)
                os.utime(output, ns=timestamps)
                actual = output.stat()
                if (actual.st_atime_ns, actual.st_mtime_ns) != timestamps:
                    raise ValueError("The filesystem cannot store the intended timestamps precisely.")

                stage("Publishing approved metadata update")
                if source.lstat().st_atime_ns != before.st_atime_ns:
                    raise ValueError("Source access time changed during the metadata update.")
                if replace:
                    revalidate()
                    replace_reviewed_original(
                        entry, output, before, authorized=original_update_authorized, revalidate=revalidate,
                    )
                else:
                    publish_reviewed_derivative(
                        entry, output, revalidate=revalidate,
                    )
                published = True
            except BaseException as exc:
                failure = exc
                raise
    except OSError as exc:
        if published:
            raise PostPublicationDurabilityError(f"Output saved, but staging cleanup failed: {exc}") from exc
        if failure is not None and failure is not exc:
            failure.add_note(f"Staging cleanup failed: {exc}")
            raise failure from exc
        raise
    return True


def execute_metadata_batch(plan, apply, *, cancelled, progress, finished,
                           stop_on_failure=False, verify=None,
                           annotate_result=None):
    """Account for the results of independent reviewed metadata operations."""
    from kim_metadata_reader import staged_metadata_session

    with staged_metadata_session():
        if verify is None:
            verify_plan(plan)
        else:
            if cancelled():
                return []
            try:
                with inspection_context(cancelled=cancelled):
                    verify()
            except ProcessCancelled:
                return []
        results = []
        total = len(plan["entries"])
        for index, entry in enumerate(plan["entries"], 1):
            if cancelled():
                break
            source = entry["source"]
            result = dict(source=source, output=entry["target"], ok=False)
            import sys
            import time

            timing = os.environ.get('KIMNG_METADATA_TIMING') == '1'
            previous_stage = None
            stage_started = time.perf_counter()

            def report_stage(label):
                nonlocal previous_stage, stage_started

                now = time.perf_counter()

                if timing and previous_stage is not None:
                    print(
                        f'KIMNG_TIMING {previous_stage}: '
                        f'{now - stage_started:.3f}s',
                        file=sys.stderr,
                        flush=True,
                    )

                previous_stage = label
                stage_started = now

                progress(index, total, source, label)

            try:
                with inspection_context(
                    cancelled=cancelled, progress=report_stage
                ):
                    stage("Checking approved metadata change")
                    if entry["status"] == "skip":
                        result["skipped"] = True
                    else:
                        result["skipped"] = apply(entry) is False
                        result["ok"] = not result["skipped"]
            except PostPublicationDurabilityError as exc:
                result.update(ok=True, warning="\n".join([str(exc), *getattr(exc, "__notes__", ())]))
            except ProcessCancelled as exc:
                result["cancelled"] = True
                if getattr(exc, "__notes__", ()):
                    result["error"] = "\n".join(exc.__notes__)
            except Exception as exc:
                result["error"] = "\n".join([str(exc), *getattr(exc, "__notes__", ())])
            if timing and previous_stage is not None:
                print(
                    f'KIMNG_TIMING {previous_stage}: '
                    f'{time.perf_counter() - stage_started:.3f}s',
                    file=sys.stderr,
                    flush=True,
                )

            if annotate_result is not None:
                annotate_result(result)
            results.append(result)
            finished(result)
            if result.get("cancelled") or (
                stop_on_failure
                and not result.get("ok")
                and not result.get("skipped")
            ):
                break
        return results
