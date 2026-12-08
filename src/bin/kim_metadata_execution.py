"""Protected staging, verification and execution for reviewed metadata actions."""
import json
import os
from pathlib import Path
import re
import stat

from kim_file_copy import _preserve_attributes, stage_verified_copy
from kim_metadata_publication import replace_reviewed_original
from kim_preview import (
    PostPublicationDurabilityError, publish_reviewed_derivative, verify_entry, verify_plan,
)
from kim_process import ProcessCancelled, inspection_context, private_stage_workspace, run_process, source_token, stage

_IMAGE_RECORD = r"%m %w %h %[orientation] %[colorspace] %[gamma] %g %T %D %#\n"
_PROFILE_VALUE = re.compile(r"base64:[A-Za-z0-9+/=]+|-")


def checked_metadata_tool(arguments):
    result = run_process(arguments, timeout=180)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail[:1000] or f"{arguments[0]} could not complete the metadata operation.")
    return result.stdout


def image_fingerprint(path):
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


def color_profiles(path):
    records, = json.loads(checked_metadata_tool(
        ["exiftool", "-j", "-b", "-f", "-a", "-G1:4", "-ICC_Profile", "--", str(path)]
    ), object_pairs_hook=list)
    profiles = [(tag, value) for tag, value in records if tag.split(":")[-1] == "ICC_Profile"]
    if any(tag.split(":")[-1] == "Error" for tag, _ in records) or any(
        not isinstance(value, str) or not _PROFILE_VALUE.fullmatch(value)
        for _, value in profiles
    ):
        raise ValueError("Could not verify all embedded color profiles.")
    return sorted(profiles)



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


def qualify_gopro_source(path):
    from kim_jpeg_gainmap import (
        scan, locate, inspect_gopro_thumbnail_mpf,
    )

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


def verify_encoded_data(before, after, coder):
    if coder in ("JPEG", "WEBP"):
        from kim_jpeg_webp_metadata import verify_selective

        if coder == "JPEG":
            original = jpeg_preservation_data(before)
            updated = jpeg_preservation_data(after)

            if qualify_gopro_source(before) is not None:
                from kim_jpeg_webp_metadata import verify_gopro_metadata_edit

                verify_gopro_metadata_edit(original, updated)
            else:
                verify_selective(original, updated, "jpeg")
        else:
            verify_selective(
                before.read_bytes(), after.read_bytes(), "webp"
            )
    elif coder in ("PNG", "APNG"):
        from kim_png_metadata import IMAGE, PRESENTATION, selected_chunks

        kinds = IMAGE | PRESENTATION
        if selected_chunks(before.read_bytes(), kinds) != selected_chunks(after.read_bytes(), kinds):
            raise ValueError("Encoded PNG image, animation or presentation chunks changed.")
    elif coder == "TIFF":
        from kim_tiff_verify import encoded_payloads

        if encoded_payloads(before) != encoded_payloads(after):
            raise ValueError("Compressed TIFF image data changed.")
    elif coder in ("HEIC", "HEIF", "AVIF"):
        from kim_isobmff_verify import verify

        verify(before.read_bytes(), after.read_bytes(),
               "avif" if coder == "AVIF" else "heif")
    else:
        raise ValueError(f"No encoded-content verifier is available for {coder}.")


def verify_metadata_scope(snapshot, output, assignments, *, removal=False, encoded_format=''):
    """Compare qualified embedded representations before releasing a private stage."""
    from collections import defaultdict
    from fnmatch import fnmatchcase
    from kim_metadata_reader import embedded_fields

    edits = dict(item[1:].split('=', 1) for item in assignments)
    if len(edits) != len(assignments):
        raise ValueError('Duplicate reviewed metadata assignment.')

    def inventory(path):
        observed = defaultdict(list)
        for key, value in embedded_fields(path, ['-G0:1:4', '-b', '-u', '-all:all', '-XMP:*', '-MakerNotes']):
            parts = key.split(':')
            group, name = parts[0], parts[-1]
            if group in ('Composite', 'ExifTool') or parts[:2] == ['File', 'System']:
                continue
            if (encoded_format == 'TIFF' and group == 'EXIF'
                    and name in ('StripOffsets', 'TileOffsets')):
                # The independent TIFF verifier compares the addressed image payloads.
                continue
            if isinstance(value, str) and value.startswith('(Binary data ') and 'extract' in value:
                raise ValueError('Cannot compare the embedded binary value of ' + key)
            observed[key].append(value)
        if not observed:
            raise ValueError('No embedded metadata inventory was available.')
        return observed

    def target(key):
        groups = key.split(':')[:-1]
        name = key.rsplit(':', 1)[-1]
        for field in edits:
            group, separator, tag = field.partition(':')
            if not separator:
                group, tag = 'EXIF', group
            if group not in groups:
                continue

            if group == 'EXIF' and not removal:
                ifd = 'IFD0' if tag in ('Artist', 'Copyright', 'ModifyDate') else 'ExifIFD'
                if ifd not in groups:
                    continue
            if tag == 'all' or fnmatchcase(name, tag):
                return field
        return None

    before, after = inventory(snapshot), inventory(output)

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
        for field in edits:
            if before_counts[field] > 1 or after_counts[field] > 1:
                raise ValueError('Ambiguous assignment target: ' + field)

    verified = set()
    for key in before.keys() | after.keys():
        field = target(key)
        if field is None:
            previous = before.get(key)
            current = after.get(key)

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
                if (
                    encoded_format == "JPEG"
                    and is_jpeg_thumbnail_offset(key)
                    and previous is not None
                    and current is not None
                    and len(previous) == len(current) == 1
                ):
                    verify_thumbnail_relocation(snapshot, output)
                    continue

                raise ValueError('Unapproved embedded metadata change: ' + key)
            continue
        values = after.get(key, [])
        if (
            not removal
            and edits[field] != ''
            and not values
            and before_counts[field] == 1
            and after_counts[field] == 1
        ):
            # The corresponding new observation is verified in
            # its own iteration. This old observation key is no
            # longer emitted by ExifTool.
            continue
        if removal or edits[field] == '':
            if values:
                raise ValueError('Reviewed metadata is still present: ' + key)
        else:
            # A scalar edit cannot authorize changes across duplicate instances.
            if (len(before.get(key, [])) > 1
                    or len(values) != 1 or field in verified):
                raise ValueError('Ambiguous assignment target: ' + key)
            actual = values[0]
            if isinstance(actual, (dict, list)):
                matches = actual == [edits[field]]
            else:
                matches = str(actual) == edits[field]
            if not matches:
                raise ValueError('Unexpected reviewed value: ' + key)
            verified.add(field)
    if not removal and any(value and field not in verified for field, value in edits.items()):
        raise ValueError('A requested metadata assignment was not verified.')


def write_exiftool(snapshot, output, assignments):
    stage_verified_copy(snapshot, output, source_token(snapshot.lstat()))
    mode = stat.S_IMODE(output.stat().st_mode)
    os.chmod(output, mode | stat.S_IWUSR)
    stage("Writing metadata to the private copy")
    checked_metadata_tool(["exiftool", "-overwrite_original_in_place", "-P", *assignments,
                           "--", str(output)])


def verify_preservation(snapshot, output, pixels, profiles, *, encoded_format=None):
    stage("Verifying image and color preservation")
    if image_fingerprint(output) != pixels or color_profiles(output) != profiles:
        raise ValueError("The metadata edit changed decoded pixels or color information.")
    if encoded_format:
        verify_encoded_data(snapshot, output, encoded_format)


def execute_staged_metadata(entry, prepare, *, mtime_ns=None, original_update_authorized=False,
                            revalidate=lambda: None):
    """Stage a validated edit or a timestamp-only copy, then publish exactly once."""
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
                revalidate()
                if replace:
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
                           stop_on_failure=False):
    """Account for the results of independent reviewed metadata operations."""
    verify_plan(plan)
    results = []
    total = len(plan["entries"])
    for index, entry in enumerate(plan["entries"], 1):
        if cancelled():
            break
        source = entry["source"]
        result = dict(source=source, output=entry["target"], ok=False)
        try:
            with inspection_context(
                cancelled=cancelled, progress=lambda label: progress(index, total, source, label)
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
        results.append(result)
        finished(result)
        if result.get("cancelled") or (
            stop_on_failure
            and not result.get("ok")
            and not result.get("skipped")
        ):
            break
    return results
