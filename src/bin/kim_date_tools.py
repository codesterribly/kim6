"""Read-only date planning used by standalone dialogs and their executor."""
import datetime as dt
import os
import re
import copy
from functools import lru_cache
from pathlib import Path
from kim_recipe_core import RecipeError
from kim_recipe_dates import explicit, timezone, assignments, display, epoch_ns
from kim_recipe_image import capture_date, NO_LEGACY_IPTC
from kim_image_encoding import canonical_file_type
from kim_process import open_inspection_fd


def ensure_still_capture_input(path, preview=False):
    """Do not let a still-photo metadata workflow weaken animation refusals.

    Header/chunk inspection is read-only and never decodes a large PSD merely
    to display the date dialog. Unsupported/truncated files still reach the
    existing metadata/tool validation; animation control always fails closed.
    """
    import struct
    import os
    fd = open_inspection_fd(path) if preview else os.open(path, os.O_RDONLY)
    with os.fdopen(fd, 'rb') as stream:
        signature=stream.read(12)
        png=signature.startswith(b'\x89PNG\r\n\x1a\n')
        webp=signature[:4]==b'RIFF' and signature[8:12]==b'WEBP'
        if not (png or webp): return
        stream.seek(8 if png else 12)
        while chunk:=stream.read(8):
            if len(chunk)!=8: return
            if png: length,tag=struct.unpack('>I4s',chunk)
            else: tag,length=struct.unpack('<4sI',chunk)
            if tag in (b'acTL',b'fcTL',b'fdAT',b'ANIM',b'ANMF'):
                raise RecipeError('Animated images are not supported by Image Capture Date actions. Select a still PNG/JPEG or use the existing animation menus; no date was changed.')
            if png and tag==b'IEND': return
            stream.seek(length+(4 if png else length%2),1)


def _source_date_uncached(path, ignore_invalid, allow_animation):
    from kim_preview import read_metadata

    if not allow_animation:
        ensure_still_capture_input(path, preview=True)
    tags = ['-EXIF:all', '-XMP:all', '-IPTC:DateCreated', '-IPTC:TimeCreated', '-FileType']
    raw = read_metadata(path, tags)
    date_tags = {name for _, *names in _DATE_FIELDS for name in names}
    if any(key.split(':')[-1] in date_tags and
           any(part.startswith('Copy') and part[4:].isdigit() for part in key.split(':')[:-1])
           for key in raw):
        raise ValueError('Ambiguous repeated date metadata.')
    exif = raw.get('ExifIFD:DateTimeOriginal'); xmp = raw.get('XMP-exif:DateTimeOriginal')
    info = {'DateTimeOriginal':exif or xmp, 'FileType':raw.get('File:FileType','')}
    if exif:
        info.update(OffsetTimeOriginal=raw.get('ExifIFD:OffsetTimeOriginal'),
                    SubSecTimeOriginal=raw.get('ExifIFD:SubSecTimeOriginal',''))
    try: capture = capture_date(info)
    except RecipeError:
        if not ignore_invalid: raise
        capture=None
    match = re.search(r'\.(\d+)',str(info['DateTimeOriginal']))
    fraction = str(info.get('SubSecTimeOriginal') or (match.group(1) if match else ''))
    return capture, fraction, canonical_file_type(info['FileType']).lower(),raw


@lru_cache(maxsize=128)
def _cache_source_date(path, ignore_invalid, stamp, allow_animation):
    return _source_date_uncached(path, ignore_invalid, allow_animation)


def source_date(path, ignore_invalid=False, allow_animation=False):
    path = os.path.abspath(os.fspath(path))

    def fingerprint():
        info = os.stat(path, follow_symlinks=False)
        return (info.st_dev, info.st_ino, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns)

    before = fingerprint()
    result = _cache_source_date(
        path, bool(ignore_invalid), before, bool(allow_animation)
    )

    if fingerprint() != before:
        _cache_source_date.cache_clear()
        raise RecipeError(
            'Source changed during date inspection. Review a fresh plan.'
        )

    return copy.deepcopy(result)


_DATE_FIELDS = (
    ('ExifIFD', 'DateTimeOriginal', 'OffsetTimeOriginal', 'SubSecTimeOriginal'),
    ('ExifIFD', 'CreateDate', 'OffsetTimeDigitized', 'SubSecTimeDigitized'),
    ('IFD0', 'ModifyDate', 'OffsetTime', 'SubSecTime'),
)
_WRITABLE_FORMATS = ('jpeg', 'png', 'tiff', 'webp', 'avif', 'heic', 'heif', 'jp2', 'jxl', 'psd')


_RAW_EXTENSIONS = frozenset((
    '.dng', '.cr2', '.cr3', '.nef', '.arw', '.raf', '.orf', '.rw2',
    '.pef', '.srw', '.3fr', '.iiq', '.kdc', '.x3f',
))


from kim_preview import IneligibleMetadata


def _require_writable(path, fmt):
    if Path(path).suffix.lower() in _RAW_EXTENSIONS:
        raise IneligibleMetadata('RAW metadata editing is unsupported.')
    if fmt not in _WRITABLE_FORMATS:
        raise RecipeError(
            fmt.upper() + ' cannot safely store the selected image capture '
            'date fields. Convert to JPEG, PNG or TIFF first.'
        )


def _existing_exif_zone(raw, tag):
    value = str(raw.get('ExifIFD:' + tag, ''))
    match = re.fullmatch(r'([+-])([01][0-9]|2[0-3]):([0-5][0-9])', value)
    if not match:
        raise RecipeError(f'{tag} requires a valid camera timezone offset. Use Set dates to choose an offset.')
    sign, hour, minute = match.groups()
    minutes = int(hour) * 60 + int(minute)
    return dt.timezone(dt.timedelta(minutes=minutes if sign == '+' else -minutes))


def _preset_dates(path, config, raw, fmt):
    """Preserve the EXIF-only field selection of the named CLI presets."""
    kind = config['kind']
    if kind == 'exif-to-file':
        stamp = capture_date({'DateTimeOriginal': raw.get('ExifIFD:DateTimeOriginal')})
        if stamp is None:
            raise IneligibleMetadata('The image has no EXIF DateTimeOriginal value.')
        stamp = stamp.replace(tzinfo=_existing_exif_zone(raw, 'OffsetTimeOriginal'))
        value = raw.get('ExifIFD:SubSecTimeOriginal')
        fraction = '' if value is None else str(value)
        if fraction and not re.fullmatch(r'[0-9]{1,9}', fraction):
            raise RecipeError('The EXIF capture date has an invalid fractional second.')
        return {'epoch_ns': epoch_ns(stamp, fraction), 'preview': display(stamp, fraction), 'args': []}

    _require_writable(path, fmt)
    fields = _DATE_FIELDS if config.get('fields') == 'all' else _DATE_FIELDS[:1]
    args = []
    if kind == 'file-to-exif':
        seconds, nanoseconds = divmod(Path(path).stat().st_mtime_ns, 10**9)
    for group, tag, offset, fraction_tag in fields:
        if kind == 'shift':
            stamp = capture_date({'DateTimeOriginal': raw.get(f'{group}:{tag}')})
            if stamp is None or not config['seconds']:
                continue
            try:
                stamp += dt.timedelta(seconds=config['seconds'])
            except OverflowError as exc:
                raise RecipeError('The adjusted date is outside the supported years.') from exc
        else:
            stamp = dt.datetime.fromtimestamp(seconds, _existing_exif_zone(raw, offset))
            args.append(f'-EXIF:{fraction_tag}={nanoseconds:09d}')
        wall = f'{stamp.year:04d}:' + stamp.strftime('%m:%d %H:%M:%S')
        args.append(f'-EXIF:{tag}={wall}')
    return {'args': args, 'current': raw, 'format': fmt,
            'preview': next((item.split('=', 1)[1] for item in args
                             if item.startswith('-EXIF:DateTimeOriginal=')), '')}


def resolve(path, config):
    kind = config['kind']; fields = config.get('fields','capture'); zone = config.get('timezone','embedded')
    if fields not in ('capture','all'): raise RecipeError('Choose the date fields to change.')
    if config.get('legacy_cli'):
        _, _, fmt, raw = source_date(
            path, ignore_invalid=True,
            allow_animation=kind == 'exif-to-file',
        )
        return _preset_dates(path, config, raw, fmt)

    if kind == 'set-file':
        capture, fraction = explicit(
            config.get('datetime', ''), zone
        )
        return {
            'epoch_ns': epoch_ns(capture, fraction),
            'preview': display(capture, fraction),
            'args': [],
        }

    if (
        kind == 'reference-to-file'
        and config.get('reference_type') == 'file'
    ):
        from kim_preview import identity

        reference = config['reference_path']
        expected = config['reference_identity']

        if identity(reference) != expected:
            raise RecipeError(
                'Reference image changed. Select it again.'
            )

        ns = Path(reference).stat().st_mtime_ns

        if identity(reference) != expected:
            raise RecipeError(
                'Reference image changed during inspection.'
            )

        seconds, subsec = divmod(ns, 10**9)
        value = dt.datetime.fromtimestamp(
            seconds, dt.timezone.utc
        )
        return {
            'epoch_ns': ns,
            'preview': display(
                value, f'{subsec:09d}'.rstrip('0')
            ),
            'args': [],
        }

    file_date_only = kind in (
        'set-file', 'reference-to-file', 'exif-to-file'
    )

    capture, fraction, fmt, raw = source_date(
        path,
        ignore_invalid=kind in (
            'set', 'file-to-exif', 'set-file',
            'reference-to-exif', 'reference-to-file'
        ),
        allow_animation=file_date_only,
    )

    if kind == 'set':
        capture, fraction = explicit(config.get('datetime',''),zone)
    elif kind == 'set-file':
        capture, fraction = explicit(
            config.get('datetime', ''), zone
        )
    elif kind in ('reference-to-exif', 'reference-to-file'):
        from kim_preview import identity

        reference = config['reference_path']

        if identity(reference) != config['reference_identity']:
            raise RecipeError(
                'Reference image changed. Select it again.'
            )

        ref_type = config['reference_type']

        if ref_type not in ('capture', 'file'):
            raise RecipeError('Invalid reference date source.')

        if ref_type == 'capture':
            capture, fraction, _, _ = source_date(
                reference,
                ignore_invalid=False,
            )

            if capture is None:
                raise RecipeError(
                    'The reference image has no usable capture date.'
                )

            if zone != 'embedded':
                capture = capture.replace(
                    tzinfo=timezone(zone)
                )

        else:
            ns = Path(reference).stat().st_mtime_ns
            seconds, subsec = divmod(ns, 10**9)

            if kind == 'reference-to-file':
                display_date = dt.datetime.fromtimestamp(
                    seconds, dt.timezone.utc
                )

                return {
                    'epoch_ns': ns,
                    'preview': display(
                        display_date,
                        f'{subsec:09d}'.rstrip('0'),
                    ),
                    'args': [],
                }

            tz = timezone(zone)

            if tz is None:
                raise RecipeError(
                    'Choose UTC or an explicit offset '
                    'for the reference file date.'
                )

            capture = dt.datetime.fromtimestamp(
                seconds, tz
            )

            fraction = f'{subsec:09d}'.rstrip('0')

        if identity(reference) != config['reference_identity']:
            raise RecipeError(
                'Reference image changed during preview.'
            )

    elif kind == 'file-to-exif':
        tz = timezone(zone)
        if tz is None: raise RecipeError('Choose a known timezone to express the File Modification Date as an Image Capture Date.')
        ns = Path(path).stat().st_mtime_ns
        capture = dt.datetime.fromtimestamp(ns//10**9,tz)
        fraction = f'{ns % 10**9:09d}'.rstrip('0')
    elif kind in ('shift','exif-to-file'):
        if capture is None:
            raise IneligibleMetadata('The selected image has no usable capture date.')
        if zone != 'embedded': capture = capture.replace(tzinfo=timezone(zone))
        if kind == 'shift':
            seconds = config.get('seconds',0)
            if type(seconds) is not int or abs(seconds) > 315576000: raise RecipeError('Choose an adjustment within ten years.')
            try: capture += dt.timedelta(seconds=seconds)
            except OverflowError as exc: raise RecipeError('The adjusted date is outside the supported years.') from exc
    else: raise RecipeError('Unknown date action')
    if kind in ('exif-to-file', 'set-file', 'reference-to-file'):
        return {
            'epoch_ns': epoch_ns(capture, fraction),
            'preview': display(capture, fraction),
            'args': [],
        }

    _require_writable(path, fmt)
    args = assignments(capture,fraction,fields,fmt not in NO_LEGACY_IPTC)
    if kind == 'shift' and fields == 'all':
        # Change only dates that exist, each by the same wall-clock delta.
        for key,subsec,offset,mirror in [('CreateDate','SubSecTimeDigitized','OffsetTimeDigitized','XMP-xmp:CreateDate'),
                                         ('ModifyDate','SubSecTime','OffsetTime','XMP-xmp:ModifyDate')]:
            value=raw.get('ExifIFD:'+key) if key=='CreateDate' else raw.get('IFD0:'+key)
            args=[a for a in args if not a.startswith(('-EXIF:'+key+'=','-EXIF:'+subsec+'=','-EXIF:'+offset+'=','-'+mirror+'='))]
            if value:
                other=capture_date({'DateTimeOriginal':value,'OffsetTimeOriginal':raw.get('ExifIFD:'+offset)})
                try: other+=dt.timedelta(seconds=config.get('seconds',0))
                except OverflowError as exc: raise RecipeError('An adjusted embedded date is outside the supported years.') from exc
                frac=str(raw.get('ExifIFD:'+subsec,''))
                wall=f'{other.year:04d}:'+other.strftime('%m:%d %H:%M:%S')
                off=other.strftime('%z'); off=off[:3]+':'+off[3:] if off else ''
                args += ['-EXIF:'+key+'='+wall, '-'+mirror+'='+wall+('.'+frac if frac else '')+off]
    return {'preview':display(capture,fraction),'args':args,'current':raw,'format':fmt}
