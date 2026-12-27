"""Read-only source preflight and job-scoped approval of exact advisories.

Only the PSD compatibility policy is predictable before decoding. All other
source diagnostics remain processing results, even when they mention PSD.
"""
import json
import os
from pathlib import Path
import stat
import tempfile

from kim_psd_source import header, PSDError, WARNING

ACKNOWLEDGMENTS = 'approved-advisories.json'


def source_identity(path):
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Source is not an independent regular file')
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _jpeg_auxiliary_warning(source):
    """Detect consequential JPEG HDR, Motion Photo, Extended XMP or C2PA losses.

    Returns a single disclosure string or None for ordinary JPEGs.
    Never decodes image pixels or invokes external tools.
    """
    from kim_jpeg_gainmap import (
        EXTENDED_XMP,
        GainMapError,
        ISO,
        XMP,
        _is_c2pa_app11,
        inspect_container_full,
        payload,
        protected_read,
        scan,
    )

    fd = os.open(source, os.O_RDONLY | getattr(os, 'O_NOATIME', 0) | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        magic = os.pread(fd, 2, 0)
        if magic != b'\xff\xd8':
            return None
        if info.st_size > 128 * 1024 * 1024:
            return (
                'JPEG exceeds the 128 MiB auxiliary inspection limit; HDR gain map, '
                'Motion Photo video, Extended XMP, or C2PA Content Credentials could '
                'not be checked and may not be retained. Original file is unchanged.'
            )
    finally:
        os.close(fd)

    data = protected_read(source)
    discarded = []
    has_hdr = False
    has_motion = False
    has_extended_xmp = False
    has_c2pa = False

    try:
        _, segments = scan(data)
    except (GainMapError, ValueError):
        return None

    for seg in segments:
        if seg.marker == 0xEB and _is_c2pa_app11(payload(data, seg)):
            has_c2pa = True
        elif seg.marker == 0xE2 and payload(data, seg).startswith(ISO):
            has_hdr = True
        elif seg.marker == 0xE1:
            pkt = payload(data, seg)
            if pkt.startswith(EXTENDED_XMP):
                has_extended_xmp = True
            elif pkt.startswith(XMP):
                if any(m in pkt for m in (b'hdrgm:', b'GainMap')):
                    has_hdr = True
                if any(m in pkt for m in (b'MotionPhoto', b'MicroVideo')):
                    has_motion = True

    if not (has_hdr or has_motion or has_extended_xmp or has_c2pa):
        return None

    try:
        inspected = inspect_container_full(data, allow_iso_xmp_reconcile=True)
        if inspected.layout.gain is not None:
            has_hdr = True
        if len(inspected.layout.video) > 0:
            has_motion = True
    except (GainMapError, ValueError):
        pass

    if has_hdr:
        discarded.append('HDR gain map')
    if has_motion:
        discarded.append('Motion Photo video')
    if has_extended_xmp:
        discarded.append('Extended XMP camera metadata')
    if has_c2pa:
        discarded.append('C2PA Content Credentials')

    if len(discarded) == 1:
        text = discarded[0]
    elif len(discarded) == 2:
        text = f'{discarded[0]} and {discarded[1]}'
    else:
        text = ', '.join(discarded[:-1]) + f', and {discarded[-1]}'
    return (
        f'Auxiliary JPEG content not retained in created output: {text}. '
        'Original file is unchanged.'
    )


def advisory_warnings_by_source(records):
    """Map canonical source path to ordered unique warning strings."""
    grouped = {}
    for record in records or ():
        if not isinstance(record, dict):
            continue
        source = record.get('source')
        warning = record.get('warning')
        if not isinstance(source, str) or not isinstance(warning, str) or not warning:
            continue
        bucket = grouped.setdefault(source, [])
        if warning not in bucket:
            bucket.append(warning)
    return grouped


def source_advisories(paths, cache=None):
    """Inspect headers / container markers per changed source; never decode pixels.

    Invalid/unreadable inputs get no advisory approval. The existing source
    validators still decide eligibility and report their errors.
    """
    cache = cache if cache is not None else {}
    result = []
    selected = set()
    for path in paths:
        # Canonicalize parent aliases without following a final-entry symlink.
        path = Path(os.path.abspath(path))
        source = str(path.parent.resolve() / path.name)
        selected.add(source)
        try:
            stamp = source_identity(source)
            previous = cache.get(source)
            if previous is not None and previous[0] == stamp:
                record = previous[1]
            else:
                record = None
                if header(source) is not None and source_identity(source) == stamp:
                    record = dict(source=source, identity=stamp, warning=WARNING)
                else:
                    aux_warning = _jpeg_auxiliary_warning(source)
                    if aux_warning is not None and source_identity(source) == stamp:
                        record = dict(source=source, identity=stamp, warning=aux_warning)
                cache[source] = (stamp, record)
            if record is not None:
                result.append(record)
        except (OSError, ValueError, PSDError):
            cache.pop(source, None)
    for source in list(cache):
        if source not in selected:
            del cache[source]
    return result


def acknowledge_advisories(records):
    """Called only by Create; no configured job means no persistent approval."""
    directory = os.environ.get('KIM_SOURCE_ADVISORY_DIR')
    if not directory:
        return
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.advisories-', dir=directory)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(records, stream)
        os.replace(temporary, directory / ACKNOWLEDGMENTS)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def undisclosed_warning_rows(directory, rows):
    """Filter successful presentation only; retain original diagnostic records.

    Require agreement between approval, processing-time identity and the source
    now. Old/partial fingerprints and unreadable approval data fail open to UI.
    """
    from types import SimpleNamespace
    try:
        approved = json.loads((Path(directory) / ACKNOWLEDGMENTS).read_text())
        if not isinstance(approved, list):
            return rows
        keys = {(entry['source'], tuple(entry['identity']), entry['warning'])
                for entry in approved
                if isinstance(entry, dict) and entry.get('warning') == WARNING
                and isinstance(entry.get('source'), str)
                and isinstance(entry.get('identity'), list) and len(entry['identity']) == 5}
    except (OSError, ValueError, KeyError, TypeError):
        return rows
    result = []
    for row in rows:
        stamp = getattr(row, 'identity', None)
        try:
            source = os.path.realpath(row.source)
            current = source_identity(row.source)
            matches = (isinstance(stamp, list) and len(stamp) == 5 and stamp == current
                       and (source, tuple(stamp), WARNING) in keys)
        except (OSError, ValueError):
            matches = False
        warnings = [warning for warning in row.warnings
                    if warning != WARNING or not matches]
        if warnings:
            result.append(SimpleNamespace(source=row.source, identity=stamp, warnings=warnings))
    return result
