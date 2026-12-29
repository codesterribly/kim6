"""Standalone read-only plans, shared Qt view and approved publication guards.

Plans are invocation-private scratch data, never user exports. Only the existing
kim_all publishers write images. Filename seeds come from its policy/affix rules.
"""
from collections import namedtuple
import time
import copy
import datetime as dt
import json
import os
from pathlib import Path
import re
from functools import lru_cache
import sys
from typing import Any, Literal, TypedDict
from kim_review_classification import BLOCKED, FULL, PARTIAL, classify_preservation
from kim_destination import (
    DestinationEntry,
    DestinationReservations,
    absolute,
    allocate,
    allocate_derivative,
    derivative_filename_seed,
    logical_absolute,
    physical_target_key,
    split_name,
    target_snapshot,
    verify_entry,
)
from kim_process import (
    PNG_SIGNATURE, checkpoint, identity, inspection_context, inspection_path,
    is_psd_header, png_review_features, run_process, webp_review_features,
    trace_clock, trace_count, trace_interval, trace_milestone, trace_span,
)


def logical_convert_plan(plan):
    return (
        plan.get('operation') == 'convert'
        and plan.get('policy') == 'create'
    )



def approved_path(plan: "ReviewPlan", path: str | os.PathLike[str]) -> str:
    if (
        logical_convert_plan(plan)
        or plan.get('operation') in ('resize', 'compress')
        or (
            plan.get('operation') == 'transform'
            and plan.get('policy') == 'create'
        )
    ):
        return logical_absolute(path)

    return absolute(path)



def read_metadata(path, tags):
    from kim_metadata_reader import embedded_fields

    fields = embedded_fields(path, tags)
    data = dict(fields)
    if len(fields) != len(data):
        raise ValueError('Repeated metadata fields cannot be represented by this planner.')
    return data


def text(value):
    if value is None: return ''
    if isinstance(value,list): return ', '.join(map(str,value))
    return str(value)


def field(data, tag):
    group,name=tag.split(':',1) if ':' in tag else ('',tag)
    groups={'EXIF':('IFD0','ExifIFD','GPS','InteropIFD'),'IPTC':('IPTC',),'ICC_Profile':('ICC_Profile','ICC-header',)}.get(group,(group,))
    values = [value for key, value in data.items() if key.split(':')[-1] == name
              and (not group or key.split(':')[0] in groups)]
    if len(values) > 1:
        raise ValueError('Ambiguous embedded metadata field: ' + tag)
    return text(values[0]) if values else ''


class BasePlanEntry(DestinationEntry, total=False):
    """Shared planning entry dictionary; workflows extend with operation fields."""

    rows: list[Any]
    args: list[str]
    metadata_format: str
    skip_reason: str
    preservation_class: Literal["Ready", "Partial", "Blocked"]
    preservation: dict[str, Any]
    action: str
    method: Literal["lossless", "preserved", "reencode"]
    method_summary: str
    method_reason: str
    exif_orientation: Any
    atime_ns: int
    preview_source: dict[str, Any]


class ExcludedPlanEntry(TypedDict, total=False):
    """Excluded, skipped, or blocked source recorded alongside active entries."""

    source: str
    identity: list[int]
    status: Literal["skip", "error"]
    reason: str
    collision_skip: bool


class ReviewPlan(TypedDict, total=False):
    """Invocation-private plan dictionary shared by verification and execution."""

    operation: str
    policy: Literal["create", "overwrite"]
    total: int
    config: dict[str, Any]
    entries: list[BasePlanEntry]
    excluded_entries: list[ExcludedPlanEntry]
    destination: str
    preservation_digest: str


def finish_entry(entry: BasePlanEntry, target: str, policy: str) -> None:
    entry['target']=target; entry['destination']=target_snapshot(target)
    entry['publication']='overwrite' if policy=='overwrite' and entry['destination']['entry'] is not None else 'create'
    if entry['publication']=='overwrite' and target!=entry['source']:
        entry['warnings'].append('Replace existing derived output (explicitly approved).')


def base_entry(path: str | os.PathLike[str], *, preserve_alias: bool = False) -> BasePlanEntry:
    source = logical_absolute(path) if preserve_alias else absolute(path)
    return dict(source=source,identity=identity(source),status='change',warnings=[],rows=[],args=[])


class IneligibleMetadata(ValueError):
    """A recognized operation-level restriction on an intact source."""


def rights_plan(entry, config):
    from kim_recipe_image import COPYRIGHT_TAGS, NO_LEGACY_IPTC
    from kim_metadata_execution import (
        metadata_assignment_target,
        reviewed_metadata_assignments,
        validate_iptc_encoding,
    )
    tags=['-FileType','-DateTimeOriginal']+['-'+t for group in COPYRIGHT_TAGS.values() for t in group]
    data=read_metadata(entry['source'],tags); fmt=field(data,'FileType').lower()
    if not fmt:
        raise ValueError('Could not establish the embedded file type.')
    if fmt=='extended webp': fmt='webp'
    entry['metadata_format'] = fmt
    if fmt not in ('jpeg','png','tiff','webp','avif','heic','heif','jp2','jxl','psd'):
        raise IneligibleMetadata('This format cannot safely store the requested rights fields: '+fmt.upper())
    year=config.get('year') or (re.match(r'^(\d{4}):',field(data,'DateTimeOriginal')) or [None,str(dt.datetime.now().year)])[1]
    changed=False
    for key,label in [('creator','Creator / Artist'),('notice','Copyright Notice'),('rights','Usage Rights')]:
        value=config.get(key,'')
        tags=[tag for tag in COPYRIGHT_TAGS[key] if fmt not in NO_LEGACY_IPTC or not tag.startswith('IPTC:')]
        if key=='notice': value=value.replace('{YEAR}',year)
        for tag in tags:
            current=field(data,tag)
            tag=metadata_assignment_target(tag)
            state='Preserve unchanged' if not value else 'Already correct' if current==value else 'Set / replace'
            entry['rows'].append([Path(entry['source']).name,label+' ('+tag+')',current or '(absent)',value or 'Preserve unchanged',state])
            if value:
                entry['args'].append('-'+tag+'='+value)
                changed |= current!=value
    try:
        validate_iptc_encoding(
            entry['source'],
            reviewed_metadata_assignments(entry['args']),
        )
    except ValueError as exc:
        raise IneligibleMetadata(str(exc)) from exc

    if not changed: entry['status']='skip'
    if '{YEAR}' in config.get('notice','') and not re.match(r'^\d{4}:',field(data,'DateTimeOriginal')) and not config.get('year'):
        entry['warnings'].append('No capture year; the existing operation uses the current calendar year ('+year+').')


def removal_plan(entry, config):
    from kim_recipe_image import GPS_TAGS, AI_TAGS
    mode=config['mode']; do_ai=mode=='ai' or config.get('remove_ai')=='true'
    tags=['-FileType','-EXIF:all','-IPTC:all','-XMP:all','-Comment','-ICC_Profile:ProfileDescription','-ICC_Profile:ProfileFileSignature']
    data = read_metadata(entry['source'], tags)
    entry['metadata_format'] = next((
        text(value).lower() for key, value in data.items() if key.split(':')[-1] == 'FileType'
    ), '')
    if not entry['metadata_format']:
        raise ValueError('Could not establish the embedded file type.')
    entry['metadata_format'] = {'extended webp': 'webp'}.get(entry['metadata_format'], entry['metadata_format'])
    if mode not in ('all', 'gps', 'ai'):
        raise ValueError('Choose a supported removal mode.')
    if Path(entry['source']).suffix.upper() in ('.DNG','.CR2','.CR3','.NEF','.ARW','.RAF','.ORF','.RW2','.PEF','.SRW','.3FR','.IIQ','.KDC','.X3F'):
        raise IneligibleMetadata('The existing metadata publisher does not edit camera RAW files.')
    gps_names = {t.split(':')[-1] for t in GPS_TAGS if '*' not in t and not t.endswith(':all')}
    ai_names = {t.split(':')[-1] for t in AI_TAGS}

    def group(key):
        return key.split(':', 1)[0]

    def tag(key):
        return key.split(':')[-1]

    gps_exif = {key for key in data if group(key) == 'GPS'}
    gps_xmp = {key for key in data if group(key).startswith('XMP-') and tag(key).startswith('GPS')}
    gps_iptc = {key for key in data if group(key) == 'XMP-iptcExt' and tag(key) in gps_names}
    gps = gps_exif | gps_xmp | gps_iptc
    ai_iptc = {key for key in data if group(key) == 'XMP-iptcExt' and tag(key) in ai_names}
    ai = set(ai_iptc)
    source_types = {key: text(value) for key, value in data.items()
                    if group(key) == 'XMP-iptcExt' and tag(key) == 'DigitalSourceType'}
    digital_ai = {key for key, value in source_types.items() if any(marker in value for marker in (
        'trainedAlgorithmicMedia', 'compositeWithTrainedAlgorithmicMedia', 'algorithmicMedia'
    ))}
    png_name = Path(entry['source']).suffix.lower() in ('.png', '.apng')
    if mode != 'all' and do_ai and not png_name and digital_ai and len(digital_ai) != len(source_types):
        raise ValueError('Mixed digital source classifications cannot be stripped safely.')
    ai.update(digital_ai)
    exif_groups = ('IFD0', 'ExifIFD', 'IFD1', 'InteropIFD')
    descriptive = {key for key in data
                   if (group(key) in (*exif_groups, 'IPTC') or group(key).startswith('XMP-')
                       or tag(key) == 'Comment')
                   and tag(key) != 'Orientation' and key not in gps and key not in ai}
    known_non_makernote = {
        'File', 'System', 'ExifTool', 'SourceFile', 'ICC_Profile', 'ICC-header',
        'IFD0', 'ExifIFD', 'IFD1', 'InteropIFD', 'GPS', 'IPTC', 'Composite',
    }
    makernotes = {
        key for key in data
        if group(key) not in known_non_makernote
        and not group(key).startswith('XMP-')
        and tag(key) not in ('FileType', 'Comment')
        and key not in gps and key not in ai
    }

    detected = []
    if mode == 'gps':
        if gps_exif:
            detected.append('EXIF GPS')
        if gps_xmp:
            detected.append('XMP GPS')
        if gps_iptc:
            detected.append('IPTC location')
    elif mode == 'ai':
        if ai_iptc:
            detected.append('IPTC AI fields')
        if digital_ai:
            detected.append('AI DigitalSourceType')
    else:
        if any(group(k) in exif_groups for k in descriptive):
            detected.append('EXIF')
        if makernotes:
            detected.append('MakerNotes')
        if any(group(k) == 'IPTC' for k in descriptive):
            detected.append('IPTC')
        if any(group(k).startswith('XMP-') for k in descriptive):
            detected.append('XMP')
        if gps:
            detected.append('GPS')
        if ai:
            detected.append('AI')
        if any(tag(k) == 'Comment' for k in descriptive):
            detected.append('Comment')
    entry['detected_categories'] = detected
    has_icc = any(k.startswith(('ICC_Profile:', 'ICC-header:')) for k in data)
    has_orientation = any(group(key) == 'IFD0' and tag(key) == 'Orientation' for key in data)
    entry['retained_categories'] = [
        label for label, present in (('ICC profile', has_icc), ('Orientation', has_orientation))
        if present
    ]

    for label,present,remove in [('Recognized GPS coordinates',bool(gps),mode in ('all','gps')),
                                 ('Recognized AI fields',bool(ai),mode=='all' or do_ai),
                                 ('Other descriptive metadata',bool(descriptive),mode=='all'),
                                 ('ICC profile',any(k.startswith(('ICC_Profile:','ICC-header:')) for k in data),False),
                                 ('Orientation',any(group(key) == 'IFD0' and tag(key) == 'Orientation' for key in data), False)]:
        entry['rows'].append([Path(entry['source']).name,label,'Present' if present else 'Not recognized / absent',
                              'Remove' if remove else 'Preserve','Requested removal' if remove else 'Unchanged'])
    if png_name:
        inspect_png_removal(entry,mode,do_ai)
    elif mode == 'all':
        inspect_native_descriptive_removal(entry)
    else:
        selected = list(GPS_TAGS) if mode == 'gps' and gps else []
        if do_ai and ai:
            selected.extend(AI_TAGS)
            if digital_ai:
                selected.append('XMP-iptcExt:DigitalSourceType')
        entry['args'] = ['-' + tag + '=' for tag in selected]
        if not entry['args']:
            entry['status'] = 'skip'
            entry['skip_reason'] = 'No matching recognized metadata.'
        elif mode == 'gps' and not do_ai and entry['metadata_format'] == 'jpeg':
            from kim_metadata_execution import qualify_gps_credentials

            # Removal qualification runs before destination allocation.
            # Execution separately enforces create-only publication.
            qualify_gps_credentials(entry, 'create')



def inspect_native_descriptive_removal(entry):
    """Classify full removal using the same native container engine."""
    fmt = entry['metadata_format']

    if fmt not in ('jpeg', 'webp', 'gif'):
        return

    if fmt == 'jpeg':
        from kim_jpeg_webp_metadata import jpeg as reconstruct
    elif fmt == 'webp':
        from kim_jpeg_webp_metadata import webp as reconstruct
    else:
        from kim_gif_metadata import reconstruct as reconstruct

    with inspection_path(entry['source']) as (_, fd):
        before = os.fstat(fd)

        with os.fdopen(os.dup(fd), 'rb') as stream:
            original = stream.read()

        after = os.fstat(fd)

        if (
            before.st_dev, before.st_ino, before.st_size,
            before.st_mtime_ns, before.st_ctime_ns,
            before.st_atime_ns,
        ) != (
            after.st_dev, after.st_ino, after.st_size,
            after.st_mtime_ns, after.st_ctime_ns,
            after.st_atime_ns,
        ):
            raise ValueError('Image changed during metadata inspection.')

    checkpoint()

    reconstructed, removed = reconstruct(original)

    checkpoint()

    if not isinstance(removed, int) or removed < 0:
        raise ValueError('Invalid native metadata inspection result.')

    if not removed:
        if reconstructed != original:
            raise ValueError('Native removal reported an inconsistent result.')

        entry['status'] = 'skip'
        entry['skip_reason'] = 'No removable container metadata.'
        entry['detected_categories'] = []
        return

    categories = entry.setdefault('detected_categories', [])

    if not categories:
        categories.append('Container metadata')

    entry['rows'].append([
        Path(entry['source']).name,
        'Container metadata',
        str(removed) + ' removable structures',
        'Remove',
        'Native container filtering',
    ])


def inspect_png_removal(entry,mode,remove_ai):
    import struct
    from kim_png_metadata import SIG,TEXT,IMAGE,PRESENTATION,MAX_TEXT,text_payload,orientation_only
    matching=0; other=0
    with inspection_path(entry['source']) as (_,fd), os.fdopen(os.dup(fd),'rb') as stream:
        if stream.read(8)!=SIG: raise ValueError('Selected PNG has an invalid container signature.')
        size=os.fstat(fd).st_size
        while stream.tell()+12<=size:
            checkpoint()
            length,tag=struct.unpack('>I4s',stream.read(8))
            if stream.tell()+length+4>size: raise ValueError('Truncated PNG metadata container.')
            if tag in TEXT or tag==b'eXIf':
                if length>MAX_TEXT: raise ValueError('PNG metadata exceeds the native safety limit.')
                payload=stream.read(length)
                if tag==b'eXIf':
                    if mode!='all': raise ValueError('Selective PNG EXIF edits require TIFF IFD filtering and are refused by the existing container engine.')
                    matching+=bool(orientation_only(payload)!=payload)
                else: matching+=text_payload(tag,payload,mode,remove_ai)!=payload
            else:
                if tag not in IMAGE|PRESENTATION:
                    if not tag[0]&0x20: raise ValueError('Unknown critical PNG chunk.')
                    if mode in ('all','ai'): other+=1
                stream.seek(length,1)
            stream.seek(4,1)
            if tag==b'IEND': break
    if matching==0 and other==0:
        entry['status']='skip'
        entry['skip_reason']='No matching removable PNG metadata.'
    else:
        cats = entry.setdefault('detected_categories', [])
        if matching and 'PNG text/EXIF' not in cats:
            cats.append('PNG text/EXIF')
        if other and 'PNG ancillary chunks' not in cats:
            cats.append('PNG ancillary chunks')
    entry['rows'].append([Path(entry['source']).name,'PNG container text / ancillary metadata',
                          f'{matching} matching text / EXIF blocks; {other} other removable chunks',
                          'Apply native '+mode+' filter','Container filter; image data, ICC and presentation chunks preserved'])
    if mode=='ai':
        for row in entry['rows']:
            if row[1]=='Other descriptive metadata': row[3]='Preserve recognized image text metadata; filter unclassified PNG metadata'; row[4]='Native PNG filtering'
        entry['warnings'].append('PNG AI removal also removes unclassified text and unknown ancillary chunks; recognized ordinary image text metadata is preserved. Mixed AI/image text or unknown XML may block safe filtering.')


def date_plan(entry, config):
    from kim_date_tools import resolve

    if (
        config.get('kind') in (
            'reference-to-exif',
            'reference-to-file',
        )
        and entry['source'] == config.get('reference_path')
    ):
        entry['status'] = 'skip'
        entry['skip_reason'] = 'Reference image, unchanged.'
        entry['rows'] = [[
            Path(entry['source']).name,
            'Reference',
            '',
            '',
            'Unchanged',
        ]]
        return
    config=dict(config,_preview=True)
    result=resolve(entry['source'],config)
    entry['args']=result['args']; entry['date_result']=result
    if 'epoch_ns' in result:
        current=Path(entry['source']).stat().st_mtime_ns
        entry['rows'].append([Path(entry['source']).name,'File Modification Date',
                              dt.datetime.fromtimestamp(current/10**9).astimezone().isoformat(),result['preview'],'Set modification time only; embedded dates preserved'])
        if current==result['epoch_ns']: entry['status']='skip'
    else:
        changed=False
        for assignment in result['args']:
            tag,value=assignment[1:].split('=',1); current=field(result['current'],tag)
            changed |= current!=value
            entry['rows'].append([Path(entry['source']).name,tag,current or '(absent)',value or 'Clear field',
                                  'Already correct' if current==value else 'Set / replace'])
        if not changed: entry['status']='skip'
    entry['warnings'].append(
        'Camera clocks keep the selected timezone interpretation. File Modification Date is preserved.'
        if 'epoch_ns' not in result else
        'Sets only the entered File Modification Date; embedded dates are unchanged.'
        if config['kind'] == 'set-file' else
        'Changes only the File Modification Date; the capture clock requires a known timezone.'
    )


class InapplicableConversion(ValueError):
    """Valid input, but the requested conversion cannot preserve content."""


def conversion_rules(input_format,frames,apng,webp_animation,config,extension):
    """The standalone encoder and its preview share these exact refusals/no-op rules.

    Header inspection supplies facts; pixel decoding and output verification
    remain in the established encoder after confirmation.
    """
    from kim_image_encoding import conversion_png_depth, conversion_tiff_mode, conversion_webp_settings, conversion_jxl_settings, format_class

    fmt=config['format'].lower(); source=format_class(input_format)
    is_xcf = source == 'XCF'
    if is_xcf:
        source = 'PNG'
    from kim_image_encoding import conversion_heif_settings, HEIF_INPUTS
    heif = conversion_heif_settings(config)
    if heif and (frames != 1 or apng or webp_animation or source not in HEIF_INPUTS):
        raise InapplicableConversion('Explicit AVIF/HEIC requires one still image in a qualified raster format.')
    jxl_mode, _, _ = conversion_jxl_settings(config)
    if jxl_mode != 'auto' and (frames != 1 or apng or webp_animation):
        raise InapplicableConversion('Explicit JPEG XL mode requires one still image.')
    webp_mode, _ = conversion_webp_settings(config)
    if webp_mode != 'auto' and (frames != 1 or apng or webp_animation):
        raise InapplicableConversion('Explicit WebP mode requires one still image.')
    png_depth = conversion_png_depth(config)
    if png_depth != 'auto' and (frames != 1 or apng or webp_animation):
        raise InapplicableConversion('Explicit PNG bit depth requires one still image.')
    from kim_image_encoding import tiff_recompression_requested
    try:
        tiff_recompression = tiff_recompression_requested(config, source, frames, apng or webp_animation)
    except ValueError as exc:
        raise InapplicableConversion(str(exc)) from exc
    if source == 'SVG' and fmt not in (
        'jpeg', 'jpg', 'jpe', 'jfif', 'bmp', 'bmp2', 'bmp3',
        'dib', 'pdf', 'ppm', 'pgm', 'pbm', 'pnm',
        'png', 'png8', 'png24', 'png32', 'png48', 'png64',
        'avif', 'webp', 'gif', 'gif87', 'heic', 'heif',
        'tif', 'tiff', 'tiff64', 'jp2', 'j2k', 'jpc', 'jxl',
    ):
        raise ValueError('Unsupported SVG raster output format.')
    if fmt == 'exr' and (
        frames != 1 or apng or webp_animation
        or source not in ('JPEG', 'PNG', 'BMP', 'TIFF')
    ):
        raise InapplicableConversion(
            'OpenEXR requires one qualified ordinary SDR still image.')
    if fmt == 'dds' and (
        frames != 1 or apng or webp_animation
        or source not in ('JPEG', 'PNG', 'BMP', 'TIFF')
    ):
        raise InapplicableConversion('DDS requires one qualified ordinary still image.')
    if source in ('EXR','HDR') and input_format.upper()!=fmt.upper():
        raise InapplicableConversion('HDR / OpenEXR requires explicit tone mapping before conversion.')
    if apng and fmt!='apng': raise InapplicableConversion('Animated PNG requires APNG output to preserve playback.')
    if frames>1 and fmt not in ('gif','tif','tiff','tiff64','webp','avif','heic','heif','apng','pdf','ico','cur'):
        raise InapplicableConversion('Requested format cannot preserve this multi-frame input.')
    # Same-format conversion without explicit processing is unnecessary.
    # Keep processing if the extension does not describe the actual format.
    if (not is_xcf and source==format_class(fmt) and format_class(extension)==source and
        not heif and not tiff_recompression and config.get('tiff_compression', 'auto') != 'jpeg' and png_depth == 'auto' and webp_mode == 'auto' and jxl_mode == 'auto' and
        not config.get('jpeg_scan') and
        config.get('jpeg_optimize')!='true' and
        config.get('bmp5')!='true' and
        config.get('strip_metadata') not in ('true', True) and
        not (fmt in ('jp2','jxl','heic','heif') and config.get('jp2_mode'))):
        return 'skip'
    if frames>1 and not apng:
        if source=='GIF' and fmt not in ('gif','apng'): raise InapplicableConversion('Animated GIF playback is not verified for this output format.')
        if source=='WEBP' and fmt!='webp': raise InapplicableConversion('Animated WebP playback cannot be preserved in this format.')
        if source in ('AVIF','HEIC'): raise InapplicableConversion('Multi-image AVIF/HEIC sequences cannot safely be re-encoded.')
        if source not in ('GIF','WEBP','AVIF','HEIC') and fmt in ('gif','gif87','webp','apng','avif','heic','heif'):
            raise InapplicableConversion('Multipage images cannot safely be converted to animated formats.')
    if frames==1 and source=='WEBP' and webp_animation and fmt!='webp':
        raise InapplicableConversion('Animated WebP requires WebP output to preserve playback.')
    return 'change'


def metadata_inspection_warnings(diagnostics):
    return [
        'Metadata inspection: ' + warning + '. Some metadata may not be retained.'
        for warning in dict.fromkeys(diagnostics)
    ]


def _conversion_metadata_groups(metadata):
    groups = {
        key.split(':', 1)[0]
        for key, value in metadata.items()
        if value not in (None, '', [], {})
    }
    relevant = groups.intersection(('EXIF', 'IFD0', 'ExifIFD', 'InteropIFD', 'GPS', 'IPTC'))
    if any(group.startswith('XMP') for group in groups):
        relevant.add('XMP')
    if any(group.startswith(('MakerNotes', 'MakerNote')) for group in groups):
        relevant.add('MakerNotes')
    return frozenset(relevant)


def conversion_impact_warnings(
    output, config, metadata, source_alpha, source_depth, *, metadata_groups=None,
):
    """Report only supported source facts and documented format impacts."""
    warnings = []
    if str(config.get("format", "")).lower() == "gif87":
        warnings.append(
            "GIF87 uses indexed color without transparency or ICC profiles. "
            "Profiled RGB colors are converted to sRGB."
        )
    elif str(config.get("format", "")).lower() == "cur":
        warnings.append(
            "Cursor colors are converted to sRGB. The hotspot defaults to "
            "the top-left pixel when no hotspot is available."
        )

    if source_alpha:
        from kim_image_encoding import (
            _CONVERT_OPAQUE_BACKGROUND_FORMATS,
            _resolved_opaque_background,
        )

        fmt = str(config.get('format', '')).lower()

        if (
            fmt in _CONVERT_OPAQUE_BACKGROUND_FORMATS
            or output in ('JPEG', 'BMP', 'PDF')
        ):
            background = _resolved_opaque_background(config)

            warnings.append(
                'Transparency: transparent areas are composited '
                'onto the reviewed background '
                + background
                + '.'
            )

        elif output == 'GIF':
            warnings.append(
                'Transparency: GIF cannot preserve partial-alpha precision.'
            )

    if (
        source_depth is not None
        and source_depth > 8
        and not config.get('heif_depth')
        and output in (
            'JPEG', 'GIF', 'BMP', 'WEBP',
            'AVIF', 'HEIC', 'ICO', 'CUR',
        )
    ):
        warnings.append(
            f'Color precision: decoded source has {source_depth} '
            'bits per channel. Output may have lower precision.'
        )

    from kim_image_encoding import conversion_png_depth

    png_depth = conversion_png_depth(config)
    if png_depth == '8' and (source_depth is None or source_depth > 8):
        warnings.append(
            'Color precision: 8-bit PNG output may reduce source color '
            'and transparency precision. The original is preserved.'
        )
    elif png_depth == '16':
        warnings.append(
            'Color precision: 16-bit PNG output does not restore detail '
            'or precision absent from the source.'
        )

    groups = (
        _conversion_metadata_groups(metadata)
        if metadata_groups is None else metadata_groups
    )
    categories = []

    if groups.intersection((
        'EXIF', 'IFD0', 'ExifIFD', 'InteropIFD', 'GPS'
    )):
        categories.append('EXIF')

    if 'IPTC' in groups:
        categories.append('IPTC-IIM')

    if 'XMP' in groups:
        categories.append('XMP')

    if categories:
        names = ', '.join(categories)

        if config.get('strip_metadata') in (True, 'true'):
            warnings.append(
                'Metadata: removal explicitly requested. '
                'Source contains ' + names + '.'
            )
        else:
            warnings.append(
                'Metadata: some ' + names
                + ' fields may not be retained.'
            )

            if output == 'JXL' and 'IPTC' in groups:
                warnings.append(
                    'JPEG XL may omit native IPTC-IIM metadata.'
                )

    if 'MakerNotes' in groups:
        warnings.append(
            'Proprietary camera metadata may not be retained.'
        )

    if output == 'JXL':
        from kim_image_encoding import conversion_jxl_settings
        mode, quality, effort = conversion_jxl_settings(config)
        if mode == 'lossy':
            warnings.append(f'JPEG XL: lossy quality {quality}, effort {effort}; color detail may be lost. '
                            'Transparency and sample depth must pass verification.')
        else:
            warnings.append('JPEG XL: the primary image is encoded losslessly.' +
                            (f' Encoder effort: {effort}.' if effort else ''))
        warnings.append('Native IPTC, proprietary camera fields and auxiliary representations '
                        'are not guaranteed to survive conversion.')

    if (
        output in ('JPEG', 'AVIF', 'HEIC')
        or (
            output == 'JP2'
            and config.get('jp2_mode') != 'lossless'
        )
    ):
        warnings.append(
            'Image quality: lossy encoding may discard image detail. '
            'Actual output size is known only after encoding.'
        )
    elif output == 'WEBP':
        from kim_image_encoding import conversion_webp_settings
        mode, quality = conversion_webp_settings(config)
        if mode == 'lossless':
            warnings.append(
                'Image quality: lossless WebP encodes the supported 8-bit RGB/alpha '
                'representation without lossy compression. It cannot restore lost detail '
                'or preserve higher source precision.'
            )
        elif mode == 'lossy':
            warnings.append(
                f'Image quality: lossy WebP quality {quality} may discard image detail.'
            )
        else:
            warnings.append(
                'Image quality: WebP may use lossy encoding under '
                'the current encoder settings.'
            )

    if output == 'GIF':
        warnings.append(
            'Color palette: GIF supports at most 256 colors per frame.'
        )

    if source_alpha and source_depth is not None:
        if source_depth > 8 and output == 'WEBP':
            warnings.append(
                'Transparency precision: WebP uses 8-bit alpha. '
                'Nearly opaque pixels may become fully opaque.'
            )

    return warnings


def conversion_plan(entry, config, registry, *, disclosure=None):
    from kim_image_encoding import (
        FormatRegistry, _resolved_opaque_background, conversion_coder_supported, format_class,
        inspect_protected_image, is_jxl_signature, output_coder,
    )

    fmt=config['format']; output=format_class(fmt)

    _resolved_opaque_background(config)

    coder = output_coder(fmt)
    capabilities = FormatRegistry.parse(registry) if isinstance(registry, str) else registry
    if not conversion_coder_supported(
        capabilities, coder, "write"
    ):
        raise ValueError(
            'Requested encoder is unavailable: ' + fmt.upper()
        )
    with inspection_path(entry['source']) as (opened,fd):
        signature = os.pread(fd, 26, 0)
        svg = Path(entry['source']).suffix.lower() == '.svg'
        psd = not svg and is_psd_header(signature)
        from kim_xcf_source import is_xcf_header
        xcf = not svg and is_xcf_header(signature)
        source_alpha = False
        source_depth = None

        if (
            signature.startswith(PNG_SIGNATURE)
            and signature[12:16] == b'IHDR'
            and len(signature) >= 26
        ):
            source_depth = signature[24]
            source_alpha = signature[25] in (4, 6)

        if svg:
            from kim_svg import conversion_raster

            try:
                width, height, _ = conversion_raster(
                    entry['source'], fd
                )
            except (ValueError, OSError) as exc:
                message = str(exc)
                if (
                    'base64' in message.lower()
                    or len(message) > 300
                    or any(len(w) > 120 for w in message.split())
                ):
                    message = 'SVG could not be processed safely.'
                raise ValueError(message) from None

            input_format = 'SVG'
            frames = 1
            source_alpha = True
            source_depth = 8

            entry['warnings'].append(
                f'SVG artwork will be rasterized at '
                f'{width} x {height} pixels. '
                'The original vector image will be preserved.'
            )

        elif xcf:
            from kim_xcf_source import parse_header, gimp_executable, WARNING
            document = parse_header(os.pread(fd, 30, 0))
            if not gimp_executable():
                raise InapplicableConversion(
                    "XCF conversion requires optional GIMP 3."
                )
            width, height, version, precision = document
            from kim_xcf_source import PRECISION_BITS, precision_warning, raster_depth
            from kim_xcf_source import FLOAT_PRECISIONS
            if raster_depth(precision) == 16 and not (precision in FLOAT_PRECISIONS and output == "EXR"):
                from kim_image_encoding import magick_native_quantum_supported
                if not magick_native_quantum_supported():
                    raise InapplicableConversion("16-bit XCF rendering requires ImageMagick Q16 without HDRI.")
            source_depth = PRECISION_BITS[precision]
            from kim_xcf_source import MAX_RENDER_BYTES
            float_exr = precision in FLOAT_PRECISIONS and output == "EXR"
            if float_exr and width * height * 16 > MAX_RENDER_BYTES:
                raise InapplicableConversion("Floating-point XCF exceeds the qualified export limits.")
            warning = (
                "OpenEXR will use 32-bit floating-point linear sRGB with premultiplied alpha."
                if float_exr else precision_warning(precision)
            )
            if warning:
                entry['warnings'].append(warning)
            source_alpha = True
            input_format = 'XCF'
            frames = 1
            entry['warnings'].append(WARNING)
            entry['warnings'].append(
                'XCF XMP is excluded from the raster export. '
                'The original remains unchanged.'
            )
        elif psd:
            from kim_psd_source import WARNING
            import struct
            if len(signature)!=26: raise ValueError('Truncated PSD header')
            version=struct.unpack('>H',signature[4:6])[0]
            height,width,depth,mode=struct.unpack('>IIHH',signature[14:26])
            if version!=1 or not width or not height or max(width,height)>30000 or width*height>256_000_000 or depth not in (8,16) or mode not in (1,3,4):
                raise ValueError('Unsupported PSD version, canvas, depth or color mode.')
            source_depth = depth
            input_format='PSD'; frames=1; entry['warnings'].append(WARNING)
        elif is_jxl_signature(signature):
            from kim_process import source_token

            records = inspect_protected_image(
                Path(entry['source']),
                source_token(os.fstat(fd)),
                timeout=60,
            )

            input_format = records[0][0]
            frames = len(records)
        else:
            from kim_process import source_token

            records = inspect_protected_image(
                Path(entry['source']),
                source_token(os.fstat(fd)),
                timeout=60,
            )

            input_format = records[0][0]
            frames = len(records)
        # Container control chunks, never a decoded frame count for preview.
        animated=False
        if signature.startswith(PNG_SIGNATURE):
            animated, transparent = png_review_features(fd)
            source_alpha |= transparent
        elif signature[:4] == b'RIFF' and signature[8:12] == b'WEBP':
            animated, transparent = webp_review_features(fd)
            source_alpha |= transparent
        _,ext=split_name(entry['source'])
        entry['input_format']=input_format
        entry['psd']=psd
        entry['xcf']=xcf

        # Comparison admission uses these already inspected
        # source characteristics. This is not authorization
        # to publish an encoded artifact.
        entry['preview_source'] = {
            'format': input_format,
            'frames': frames,
            'animated': bool(animated),
            'width': (
                width if svg or psd or xcf
                else int(records[0][1])
            ),
            'height': (
                height if svg or psd or xcf
                else int(records[0][2])
            ),
        }

        entry['status']=conversion_rules(input_format,frames,animated and format_class(input_format)=='PNG',
                                         animated and format_class(input_format)=='WEBP',config,ext[1:])
    if entry['status']=='skip':
        entry['skip_reason']='Already '+format_class(input_format)+'; no conversion required.'
        return

    if output == 'EXR':
        from kim_image_encoding import exr_encoder_available
        if not exr_encoder_available():
            raise InapplicableConversion(
                'The installed FFmpeg build does not provide the OpenEXR encoder.'
            )
    if xcf and output in ('EXR', 'DDS'):
        entry['warnings'].append(
            'Embedded RGB profiles are converted to sRGB before encoding. '
            'DDS uses 8-bit samples and lossy texture compression.' if output == 'DDS' else
            'Embedded RGB profiles are converted to sRGB before linear floating-point export.'
        )
    if output == 'EXR' and not xcf:
        from kim_image_encoding import qualify_exr_source
        try:
            qualify_exr_source(
                Path(entry['source']), tuple(entry['identity'][:5]),
                input_format)
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc

        entry['warnings'].append(
            'OpenEXR: linear-light RGB, 16-bit half-precision floating-point '
            'channels and lossless ZIP compression. Color conversion may '
            'round samples. SDR conversion does not create HDR detail. '
            'Embedded photographic metadata may not be retained.'
        )

    if output == 'DDS' and not xcf:
        from kim_image_encoding import qualify_dds_source
        try:
            qualify_dds_source(
                Path(entry['source']), tuple(entry['identity'][:5]),
                input_format)
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc

        entry['warnings'].append(
            'DDS: lossy DXT1/DXT5 texture compression; one surface without '
            'mipmaps. Color detail may change. Embedded photographic '
            'metadata is not guaranteed to survive.'
        )

    from kim_image_encoding import qualify_tiff_recompression, tiff_recompression_requested, qualify_tiff_jpeg
    if config.get('tiff_compression') == 'jpeg' and not xcf:
        try:
            qualify_tiff_jpeg(Path(entry['source']), tuple(entry['identity'][:5]))
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc
        entry['warnings'].append(
            'JPEG-compressed TIFF: lossy encoding at quality 90. '
            'Decoded color samples may change. The original is preserved.'
        )
    if tiff_recompression_requested(config, input_format, frames, animated):
        facts = entry['preview_source']
        try:
            qualify_tiff_recompression(Path(entry['source']), tuple(entry['identity'][:5]),
                                       frames, (facts['width'], facts['height']))
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc
        entry['warnings'].append(
            f'TIFF recompression: {frames} page' + ('s' if frames != 1 else '') +
            '; decoded samples, page order, precision, orientation and embedded ICC profiles '
            'must be preserved. Some other TIFF metadata may not be retained.'
        )

    from kim_image_encoding import conversion_jxl_settings
    from kim_image_encoding import conversion_heif_settings
    heif = conversion_heif_settings(config)
    if heif and xcf:
        from kim_image_encoding import heif_backend
        try:
            heif_backend(output)
        except ValueError as exc:
            raise InapplicableConversion(str(exc)) from exc
        entry['warnings'].append(
            'AVIF/HEIC encoder checks and portable metadata handling apply '
            'to the rendered XCF composite. Transparency and color must '
            'meet the selected encoder settings.'
        )
    if heif and not xcf:
        from kim_image_encoding import inspect_protected_icc, qualify_heif_source
        source = Path(entry['source'])
        identity = tuple(entry['identity'][:5])
        profile = inspect_protected_icc(source, identity)
        try:
            source_depth, heif_alpha = qualify_heif_source(
                source, identity, format_class(input_format),
                output, profile, heif[2])
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc
        entry['warnings'].append(
            f'Color precision: {source_depth}-bit input to {heif[2]}-bit output. '
            + ('Precision will be reduced. ' if source_depth > int(heif[2]) else '')
            + 'Supported RGB profiles and portable EXIF, GPS and XMP metadata will be retained and verified. '
            'Native IPTC-IIM, proprietary camera and unqualified metadata may be omitted; '
            'image geometry metadata is normalized.'
        )
        if heif_alpha:
            entry['warnings'].append(
                'Transparency: exact 8-bit alpha preservation; color encoding remains lossy.'
            )
    if output == 'PAM':
        from kim_image_encoding import qualify_pam_source

        if frames != 1 or animated or psd or svg or xcf:
            raise InapplicableConversion(
                'PAM requires a qualified ordinary still-image source.'
            )

        try:
            pam = qualify_pam_source(
                Path(entry['source']),
                tuple(entry['identity'][:5]),
            )
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc

        entry['pam_representation'] = pam
        entry['warnings'].append(
            f"PAM representation: {pam['tuple_type']}, "
            f"{pam['bits']}-bit samples. "
            "PAM cannot retain embedded metadata or ICC profiles."
        )

    lossy_jxl = conversion_jxl_settings(config)[0] == 'lossy'
    lossy_profile = b''
    profile_model = None
    if lossy_jxl and not (psd or svg or xcf):
        from kim_image_encoding import inspect_protected_icc, _validate_icc_profile_header
        lossy_profile = inspect_protected_icc(Path(entry['source']), tuple(entry['identity'][:5]))
        if lossy_profile:
            profile_model = _validate_icc_profile_header(lossy_profile)
            if profile_model not in (b'RGB ', b'GRAY'):
                raise InapplicableConversion('Lossy JPEG XL requires a qualified RGB or grayscale ICC profile.')
    if (
        frames == 1
        and not animated
        and not (psd or svg or xcf)
        and not heif
        and (lossy_jxl or format_class(input_format) in (
            'AVIF', 'HEIC', 'WEBP', 'JXL', 'TIFF', 'JP2',
        ))
    ):
        from kim_image_encoding import (
            inspect_conversion_channel_properties,
        )
        from kim_process import source_token

        source = Path(entry['source'])

        depth, alpha = inspect_conversion_channel_properties(
            source,
            source_token(source.lstat()),
            **({'require_srgb': True, 'profile_model': profile_model} if lossy_jxl else {}),
        )

        if depth is not None:
            source_depth = depth

        if alpha is not None:
            source_alpha = source_alpha or alpha
    from kim_image_encoding import (
        inspect_conversion_auxiliary_warnings,
        conversion_output_geometry,
    )

    if frames == 1 and not animated and not psd and not svg and not xcf:
        facts = entry['preview_source']
        orientation = "Undefined"

        if output in ('AVIF', 'HEIC'):
            from kim_process import source_token

            oriented = inspect_protected_image(
                Path(entry['source']),
                source_token(Path(entry['source']).lstat()),
                include_orientation=True,
                timeout=60,
            )

            if (
                len(oriented) != 1
                or oriented[0][1:3] != (
                    facts['width'], facts['height']
                )
            ):
                raise ValueError(
                    'Cannot establish reviewed image orientation.'
                )

            orientation = oriented[0][3]

        dimensions = conversion_output_geometry(
            facts['width'],
            facts['height'],
            output,
            orientation,
        )

        entry['output_dimensions'] = list(dimensions)

        if dimensions != (facts['width'], facts['height']):
            if output in ('ICO', 'CUR'):
                entry['warnings'].append(
                    f'Icon dimensions: {dimensions[0]} × {dimensions[1]}. '
                    'The image will be reduced proportionally to fit '
                    'within 256 × 256 pixels.'
                )
            else:
                entry['warnings'].append(
                    f'Image orientation will be applied to the pixels. '
                    f'Output dimensions: {dimensions[0]} × {dimensions[1]}.'
                )

    source_format = format_class(input_format)
    reusable_disclosure = (
        source_format == 'JPEG' and output == 'WEBP'
        and frames == 1 and not animated
    )
    reuse = reusable_disclosure and disclosure is not None
    if reusable_disclosure:
        trace_count("cache.convert_disclosure.hit" if reuse else "cache.convert_disclosure.miss")
    if reuse:
        auxiliary_warnings, metadata_warnings, groups, has_icc = disclosure
    else:
        auxiliary_warnings = inspect_conversion_auxiliary_warnings(
            entry['source'], source_format,
        )
    entry['warnings'].extend(auxiliary_warnings)

    if output == 'JXL' or input_format == 'JXL':
        if input_format in ('PSD', 'SVG'):
            raise ValueError(
                'JPEG XL export from this specialized source '
                'requires additional qualification.'
            )

        if frames != 1 or animated:
            raise ValueError(
                'Animated and multipage JPEG XL conversion '
                'is not yet supported.'
            )


    if not reuse:
        metadata_warnings = []
        fields = []
        if input_format not in ('SVG', 'XCF'):
            from kim_metadata_reader import embedded_fields

            fields = embedded_fields(
                entry['source'],
                [
                    '-ICC_Profile:ProfileDescription',
                    '-ICC_Profile:ProfileFileSignature',
                    '-EXIF:all',
                    '-IPTC:all',
                    '-XMP:all',
                    '-MakerNotes:all',
                    '-JUMBF:all',
                ],
                warnings=metadata_warnings,
            )

        # Preserve the existing last-value semantics for repeated fields.
        data = dict(fields)
        groups = _conversion_metadata_groups(data)
        has_icc = any(
            key.split(':')[-1] == 'ProfileFileSignature' and bool(value)
            for key, value in data.items()
        )
        if (
            reusable_disclosure
            and sum(map(len, metadata_warnings)) + len(metadata_warnings) <= 4096
        ):
            disclosure = (tuple(auxiliary_warnings), tuple(metadata_warnings), groups, has_icc)

    entry['warnings'].extend(metadata_inspection_warnings(metadata_warnings))
    if heif and not xcf:
        from kim_image_encoding import heif_portable_metadata, validate_heif_metadata_warnings
        try:
            validate_heif_metadata_warnings(metadata_warnings, format_class(input_format))
        except ValueError as exc:
            raise InapplicableConversion(str(exc)) from exc
        portable = heif_portable_metadata(fields)
        if any(len(values) != 1 for values in portable.values()):
            raise InapplicableConversion('Duplicate portable metadata requires additional AVIF/HEIC qualification.')
    if heif and has_icc and not profile:
        raise InapplicableConversion('Cannot safely establish the source ICC profile.')
    if lossy_jxl:
        if has_icc and not lossy_profile:
            raise InapplicableConversion('Cannot safely establish the source ICC profile.')
        if lossy_profile:
            has_icc = True
            entry['warnings'].append(
                'JPEG XL: profile-preserving lossy encoding requires exact decoded ICC retention. '
                'Compression efficiency may be lower than for unprofiled images.'
            )
    if psd and mode==4 and not has_icc:
        raise ValueError('Unprofiled CMYK PSD has unknown source colors; assign a valid ICC profile before exporting.')
    if psd and fmt=='pdf':
        entry['warnings'].append('Export one PDF page with sRGB pixels at 72 pixels per inch; camera/descriptive metadata and embedded ICC are removed. Photoshop source is preserved.')
    elif psd:
        entry['warnings'].append('Photoshop pixels are normalized to sRGB. Original CMYK/grayscale profiles are not copied onto transformed pixels; existing output profile checks apply.')
    elif has_icc:
        from kim_image_encoding import ICC_BEARING_ORDINARY_CODERS

        if output in ICC_BEARING_ORDINARY_CODERS:
            entry['warnings'].append(
                'Embedded ICC color profile will be retained '
                'where supported.'
            )
        else:
            entry['warnings'].append(
                'The selected format may not retain '
                'the embedded ICC color profile.'
            )
    entry['input_format']=input_format
    entry['psd']=psd

    entry['warnings'].extend(
        conversion_impact_warnings(
            output, config, None, source_alpha, source_depth, metadata_groups=groups
        )
    )

    if psd and output in ('JPEG', 'BMP', 'PDF'):
        bg = str(config.get('background') or '#FFFFFF').upper()
        bg_label = 'white' if bg == '#FFFFFF' else bg
        entry['warnings'].append(
            f'Photoshop composite: uses an opaque {bg_label} background '
            'for this output.'
        )

    if frames>1 or animated:
        entry['warnings'].append(
            'Animation/pages: preservation must pass existing '
            'output verification before publication.'
        )

    return disclosure if reusable_disclosure else None


def build_recipe_review(
    files, config, progress, cancelled, entry_ready=None,
    review_cache=None,
):
    """Present shared Recipe plans using the progressive review table."""
    import kim_recipe_core as core

    recipe = core.validate(config['recipe'])
    directory = config.get('directory') or None

    if directory:
        recipe['destination'] = {
            'mode': 'directory',
            'ask': False,
            'path': directory,
        }
    else:
        recipe['destination'] = {'mode': 'beside'}

    recipe = core.validate(recipe)

    rows = []
    entries = []

    cache = review_cache if review_cache is not None else {}

    prior_cache = dict(cache)

    def inspect_one(index, path):
        with inspection_context(
            progress=lambda _: None,
            cancelled=cancelled,
        ):
            return inspect_entry(index, path)

    def inspect_entry(index, path):
        cache_key = (
            'recipe-review',
            os.path.abspath(path),
        )

        cached = prior_cache.get(cache_key)

        previous = None
        previous_entry = None

        if cached is not None:
            previous, previous_entry = cached

        row, reused = core.inspect_review_source(
            recipe,
            path,
            previous=previous,
        )



        entry = {
            'source': str(path),
            'status': 'error',
            'warnings': list(row.warnings),
            'rows': [],
            'args': [],
        }

        unresolved = [
            problem for problem in row.problems
            if not problem.startswith(
                'Output collision: approved filename already exists:'
            )
        ]

        if unresolved or row.approved is None:
            reason = '; '.join(
                unresolved or row.problems
            )

            if any(
                text in reason.casefold()
                for text in (
                    'animated',
                    'single-frame',
                    'image sequences',
                    'unsupported input image format',
                )
            ):
                entry['status'] = 'skip'
                entry['skip_reason'] = reason
                entry['action_text'] = reason
            else:
                entry['error'] = reason

        else:
            entry['status'] = 'change'
            entry['target'] = row.output
            entry['action_text'] = (
                f"{row.properties['width']:,}"
                + ' × '
                + f"{row.properties['height']:,}"
            )

            if reused:
                entry['warnings'] = list(
                    previous_entry.get('warnings', [])
                )

            elif (
                row.format == 'jpeg'
                and row.properties.get('source_format') != 'jpeg'
            ):
                from kim_image_encoding import magick_input
                from kim_recipe_image import run

                try:
                    opaque = run([
                        'magick',
                        magick_input(
                            row.properties['source_format'].upper()
                        ),
                        '-format', '%[opaque]',
                        'info:',
                    ], source=Path(path)).strip().casefold()

                    if opaque == 'false':
                        entry['warnings'].append(
                            'Transparent areas will be '
                            'composited against white.'
                        )

                    elif opaque != 'true':
                        entry['warnings'].append(
                            'Image transparency could not '
                            'be determined.'
                        )

                except (OSError, ValueError) as exc:
                    entry['warnings'].append(
                        'Image transparency could not '
                        'be determined: ' + str(exc)
                    )


        checkpoint()

        return cache_key, row, entry

    def remember(index, result):
        key, row, entry = result

        if core.reusable_review_identity(
            files[index], row
        ) is not None:
            cache[key] = (
                copy.deepcopy(row),
                copy.deepcopy(entry),
            )
        else:
            cache.pop(key, None)

    for index, result in core.ordered_review_inspections(
        files,
        inspect_one,
        cancelled,
        started=lambda index, path:
            progress(index, len(files), str(path)),
        completed=remember,
    ):
        key, row, entry = result

        rows.append(row)
        entries.append(entry)

        if entry_ready:
            entry_ready(index, copy.deepcopy(entry))

    checkpoint()

    if cancelled() or len(rows) != len(files):
        raise ValueError('Planning cancelled')

    core.number_review_outputs(rows)
    core.block_output_collisions(rows)

    # Reconcile the entire selection before approval.
    for entry, row in zip(entries, rows):
        if entry['status'] == 'skip':
            continue

        if row.problems:
            entry['status'] = 'error'
            entry['error'] = '; '.join(row.problems)
            entry.pop('target', None)
        else:
            entry['status'] = 'change'
            entry['target'] = row.output

    return {
        'operation': 'webexport',
        'policy': 'create',
        'total': len(files),
        'config': config,
        'entries': entries,
        'recipe': recipe,
        'recipe_rows': rows,
    }


def approve_recipe_review(plan):
    """Authorize only the ready rows displayed during review."""
    from kim_recipe_core import approve_rows

    ready = [
        (entry, row)
        for entry, row in zip(
            plan['entries'], plan['recipe_rows']
        )
        if entry['status'] == 'change'
    ]

    if not ready:
        raise ValueError('No ready images to export.')

    sources = [entry['source'] for entry, row in ready]
    rows = [row for entry, row in ready]

    for entry, row in ready:
        if entry['target'] != row.output:
            raise ValueError(
                'The reviewed output filename changed.'
            )

    approved = approve_rows(
        plan['recipe'], sources, rows
    )

    plan['approved_recipe_outputs'] = approved
    plan['approved_recipe_sources'] = sources

    return plan



_CONVERT_DISCLOSURE_LIMIT = 4096
_ConvertInspection = namedtuple("_ConvertInspection", "identity context entry disclosure")


class ConversionInspectionPool:
    """Inspect ordered Convert requests and retain the latest result per source."""

    def __init__(
        self, files, config, registry, conversion_context,
        cache, cancelled,
    ):
        from contextlib import ExitStack
        from kim_process import ordered_inspections, review_inspection_worker_count

        self.cache = cache
        self.config = config
        self.registry = registry
        self.context = conversion_context
        self.stack = ExitStack()
        self.observations = iter(())
        self.keys = set()

        workers = review_inspection_worker_count(len(files))
        if workers == 1:
            return

        jobs = []
        seen = set()

        for path in files:
            if cancelled():
                raise ValueError("Planning cancelled")

            try:
                entry = base_entry(path, preserve_alias=config.get("policy") == "create")
            except Exception:
                # The serial planner reports invalid sources.
                continue

            physical = tuple(entry["identity"][:2])
            if physical in seen:
                continue
            seen.add(physical)

            key = (entry["source"], tuple(entry["identity"]))
            cached = self.matching(key)
            if cached is None or cached.context != self.context:
                # Pass an immutable observation into each worker. Only the
                # planner thread reads and updates the cache itself.
                jobs.append((key, entry, cached.disclosure if cached else None))
                self.keys.add(key)

        if jobs:
            try:
                self.stack.enter_context(inspection_context(cancelled=cancelled))
                self.observations = self.stack.enter_context(
                    ordered_inspections(self.inspect_job, jobs, workers=workers)
                )
            except BaseException:
                self.stack.close()
                raise

    def matching(self, key):
        source, stamp = key
        cached = self.cache.get(source)
        return cached if cached is not None and cached.identity == stamp else None

    def inspect(self, entry, disclosure):
        try:
            observed = conversion_plan(
                entry, self.config, self.registry, disclosure=disclosure
            )
        except InapplicableConversion as exc:
            entry["status"] = "skip"
            entry["skip_reason"] = str(exc)
            entry.setdefault("input_format", "Image")
            observed = None

        checkpoint()
        if identity(entry["source"]) != entry["identity"]:
            raise ValueError("Source changed during inspection; review a fresh plan.")
        return observed if observed is not None else disclosure

    def inspect_job(self, job):
        key, entry, disclosure = job
        from kim_process import ProcessCancelled

        try:
            return key, entry, self.inspect(entry, disclosure), None
        except ProcessCancelled:
            raise
        except Exception as exc:
            return key, None, None, exc

    def observation(self, entry):
        checkpoint()
        key = (entry["source"], tuple(entry["identity"]))
        cached = self.matching(key)
        if cached is not None and cached.context == self.context:
            trace_count("cache.convert_plan.hit")
            return copy.deepcopy(cached.entry)
        trace_count("cache.convert_plan.miss")
        if cached is None and key[0] in self.cache:
            trace_count("cache.convert_plan.invalidation")

        disclosure = cached.disclosure if cached else None
        if key in self.keys:
            for observed_key, observed, facts, error in self.observations:
                self.keys.discard(observed_key)
                if observed_key == key:
                    if error is not None:
                        raise error
                    entry, disclosure = observed, facts
                    break
            else:
                disclosure = self.inspect(entry, disclosure)
        else:
            disclosure = self.inspect(entry, disclosure)

        checkpoint()
        # Keep one plan per path and cap additional disclosure retention.
        # An uncached source remains fully eligible for fresh inspection.
        if (
            len(self.cache) >= _CONVERT_DISCLOSURE_LIMIT
            and not (cached and cached.disclosure is not None)
        ):
            disclosure = None
        self.cache[key[0]] = _ConvertInspection(
            key[1], self.context, copy.deepcopy(entry), disclosure
        )
        return entry

    def close(self):
        self.stack.close()
        self.keys.clear()


@trace_span("review.plan", detail=False)
def build_plan(operation,policy,files,config=None,seeds=None,progress=lambda *_:None,cancelled=lambda:False,conversion_cache=None,entry_ready=None):
    from kim_process import ProcessCancelled
    from kim_settings_file import read_workflow_planning_preferences

    collision_policy = (
        read_workflow_planning_preferences()["collision_policy"]
        if operation == "convert" and policy == "create"
        else "number"
    )

    config=dict(config or {},policy=policy); reserved=DestinationReservations(); identities=set(); entries=[]
    if operation == 'webexport':
        from kim_recipe_image import checked_input_headers
        from kim_psd_source import source_session

        with (
            inspection_context(cancelled=cancelled),
            source_session(),
            checked_input_headers({}),
        ):
            return build_recipe_review(
                files, config, progress, cancelled, entry_ready,
                review_cache=conversion_cache,
            )

    registry = None
    conversion_context = None
    if operation == 'convert':
        import subprocess
        from kim_image_encoding import FormatRegistry, magick_format_listing

        config_key = json.dumps(config, sort_keys=True)

        with inspection_context(cancelled=cancelled):
            checkpoint()

            try:
                registry_output, registry = magick_format_listing()
            except (OSError, ValueError, subprocess.SubprocessError):
                registry_output = ''
                registry = FormatRegistry.parse('')

            conversion_context = (
                config_key,
                registry_output,
            )

    inspection_pool = None
    replan_started = None

    if operation == "convert":
        if conversion_cache is None:
            conversion_cache = {}

        started = trace_clock()
        if started is not None and any(
            cached.context != conversion_context for cached in conversion_cache.values()
        ):
            replan_started = started

        inspection_pool = ConversionInspectionPool(
            files, config, registry, conversion_context,
            conversion_cache, cancelled,
        )

    try:
        number=[config.get('start',1),config.get('value',''),config.get('padding',3)]
        with inspection_context(cancelled=cancelled):
            for index,path in enumerate(files):
                if cancelled(): raise ValueError('Planning cancelled')
                progress(index,len(files),str(path)); entry=dict(source=str(path),status='error',warnings=[],rows=[],args=[])
                try:
                    preserve_alias = (
                        operation in ('strip', 'copyright') or (operation == 'convert' and policy == 'create')
                    )
                    entry = base_entry(
                        path, preserve_alias=preserve_alias
                    )
                    key=tuple(entry['identity'][:2])
                    if key in identities: raise ValueError('The same source identity was selected more than once.')
                    identities.add(key); source=entry['source']
                    if operation=='rename':
                        from kim_filename import standalone,DATE_FORMATS
                        method=config['method']; stem,ext=split_name(source)
                        if method=='exifdate':
                            # Retain the standalone executor's documented fallback order.
                            value=''; used=''
                            with inspection_path(source) as (opened,fd):
                                for tag in ('DateTimeOriginal','CreateDate','ModifyDate'):
                                    with os.fdopen(os.dup(fd),'rb') as stream:
                                        stream.seek(0)
                                        result=run_process(['exiftool','-s3','-'+tag,'-d',DATE_FORMATS[config['value']],'--','-'],text=True,stdin=stream)
                                    if result.returncode or result.stderr.strip():
                                        raise ValueError('Could not inspect the embedded date for Rename.')
                                    if result.stdout.strip(): value=result.stdout.strip(); used=tag; break
                            if not value:
                                entry['rejection_reason'] = 'missing_embedded_date'
                                raise ValueError('No embedded date for the filename.')
                            if not re.fullmatch(r'(?:IMG-)?\d{8}_\d{6}|\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}',value):
                                raise ValueError('No valid embedded date for the filename.')
                            name=value
                            if used!='DateTimeOriginal': entry['warnings'].append('No image capture date; existing rename behavior uses '+used+'.')
                        else: name=standalone(stem,method,config.get('value',''),config.get('replacement',''),number[0],number[2])
                        if not name or name in ('.','..') or any(c in name for c in '/\n\r'):
                            raise ValueError('Enter a filename without slashes or line breaks.')
                        directory=config.get('directory') or str(Path(source).parent)
                        if not Path(directory).is_absolute(): raise ValueError('Choose an absolute destination directory.')
                        candidate=str(Path(directory)/(name+ext))
                        unchanged=(
                            method in (
                                'lowercase','uppercase','spacestodash',
                                'spacestounderscore','underscorestospace',
                                'dashestospace','overwrite'
                            )
                            and name + ext == os.path.basename(source)
                            and absolute(candidate)==source
                        )
                        if unchanged:
                            entry['status']='skip'
                            entry['skip_reason']='Filename already satisfies this rename.'
                            target=source
                            reserved.add(source)
                        else:
                            target=allocate(source,candidate,policy,reserved,'_' if method=='exifdate' or policy=='create' else None,number if method=='sequential' else None,rename=True)
                        if target!=absolute(candidate): entry['warnings'].append('Filename collision: the displayed filename includes planned collision numbering.')
                        if method=='sequential': number[0]+=1
                        if target==source: entry['status']='skip'
                        finish_entry(entry,target,'create' if target!=source else policy)
                        entry['rows']=[[Path(source).name,Path(target).name,str(Path(target).parent),{'sequential':'Sequential numbering','exifdate':'Embedded date filename','lowercase':'Lowercase','uppercase':'Uppercase','spacestodash':'Spaces to dashes','spacestounderscore':'Spaces to underscores','underscorestospace':'Underscores to spaces','dashestospace':'Dashes to spaces','addprefix':'Add prefix','addsuffix':'Add suffix','overwrite':'Replace text'}[method],'Unchanged' if target==source else ('Rename selected original' if policy=='overwrite' else 'Create renamed copy')]]
                    else:
                        if operation in ('copyright', 'strip'):
                            observation_config = {k: v for k, v in config.items() if k != 'directory'}
                            key = (source, tuple(entry['identity']), operation,
                                   json.dumps(observation_config, sort_keys=True))
                            cached = (conversion_cache or {}).get(key)
                            if cached is None:
                                observe = rights_plan if operation == 'copyright' else removal_plan
                                observe(entry, config)
                                if identity(source) != entry['identity']:
                                    raise ValueError('Source changed during metadata inspection.')
                                if conversion_cache is not None:
                                    conversion_cache[key] = copy.deepcopy(entry)
                            else:
                                entry = copy.deepcopy(cached)
                        elif operation=='date': date_plan(entry,config)
                        elif operation=='convert':
                            # Source observations precede destination allocation.
                            entry = inspection_pool.observation(entry)
                        else: raise ValueError('Unsupported preview operation')
                        candidate = (source if operation in ('strip', 'copyright', 'date') and policy == 'overwrite'
                                     else seeds[index] if seeds else source)
                        effective='create' if entry.get('psd') else policy
                        if entry['status']=='skip':
                            target=source
                            reserved.add(
                                physical_target_key(source)
                                if preserve_alias else source
                            )
                            planned_parent = None
                        else:
                            from kim_destination import CollisionSkippedError

                            planned_parent = (
                                physical_target_key(candidate)[:2]
                                if preserve_alias else None
                            )
                            try:
                                target=allocate(
                                    source, candidate, effective, reserved,
                                    '_' if operation=='convert' else '-',
                                    preserve_alias=preserve_alias,
                                    collision_policy=collision_policy,
                                )
                            except CollisionSkippedError as exc:
                                entry['status'] = 'skip'
                                entry['skip_reason'] = str(exc)
                                target = source
                                planned_parent = None
                        finish_entry(entry,target,effective)
                        if (
                            planned_parent is not None
                            and tuple(entry['destination']['parent']) != planned_parent
                        ):
                            raise ValueError(
                                'Destination directory changed during review.'
                            )
                        normalize = logical_absolute if preserve_alias else absolute
                        if entry['status']!='skip' and target!=normalize(candidate):
                            entry['warnings'].append('Filename collision: the displayed filename includes planned collision numbering.')
                        if operation=='convert':
                            skipped=entry['status']=='skip'
                            entry['rows']=[[
                                Path(source).name,
                                '(no output)' if skipped else Path(target).name,
                                '' if skipped else str(Path(target).parent),
                                conversion_action_text(
                                    entry['input_format'],
                                    config['format'],
                                    config if not skipped else None,
                                ),
                                'Skipped' if skipped else ('Replace file' if entry['publication']=='overwrite' else 'Create file')
                            ]]
                    if identity(source)!=entry['identity']: raise ValueError('Source changed during inspection; review a fresh plan.')
                except Exception as exc:
                    if operation == 'convert' and isinstance(exc, ProcessCancelled):
                        raise
                    if isinstance(exc, IneligibleMetadata):
                        entry['rejection_reason'] = 'ineligible_metadata'
                    entry['status']='error'; entry['error']=str(exc)
                    entry['rows']=[[Path(path).name,'','','','Blocking error: '+str(exc)]]
                entries.append(entry)

                if entry_ready is not None:
                    entry_ready(index, copy.deepcopy(entry))

        # A derived target must never alias a different selected original.
        selected={tuple(e['identity'][:2]) for e in entries if 'identity' in e}
        for entry in entries:
            destination=entry.get('destination',{}).get('entry')
            if destination and tuple(destination[:2]) in selected and entry['target']!=entry['source']:
                entry['status']='error'; entry['error']='Destination aliases a selected source.'
                for row in entry['rows']: row[4]='Blocking error: '+entry['error']
        return dict(operation=operation,policy=policy,total=len(files),config=config,entries=entries)
    finally:
        if inspection_pool is not None:
            inspection_pool.close()
        trace_interval("review.convert.settings_replan", replan_started, detail=False)


def verify_dependencies(plan: ReviewPlan) -> None:
    config = plan.get('config') or {}

    if config.get('kind') in (
        'reference-to-exif',
        'reference-to-file',
    ):
        reference = config.get('reference_path')

        if (
            not reference
            or not os.path.isabs(reference)
            or os.path.islink(reference)
        ):
            raise ValueError(
                'Reference must be a regular local image file.'
            )

        selected = {
            entry['source'] for entry in plan['entries']
        }

        if reference not in selected and any(
            entry.get('target') == reference
            for entry in plan['entries']
        ):
            raise ValueError(
                'A separate reference cannot be an output target.'
            )

        if identity(reference) != config.get('reference_identity'):
            raise ValueError(
                'Reference image changed after preview. '
                'Review again.'
            )

    if plan.get('operation') == 'location':
        from kim_location import verify_dependencies as verify_location
        verify_location(plan)


class PreservationDigestRecord(TypedDict):
    """Canonical per-entry preservation fields bound into approval digests."""

    source: str | None
    preservation_class: str | None
    warnings: list[str]


def _preservation_approval_digest(plan: ReviewPlan) -> str:
    """Hash reviewed preservation classifications and warning disclosures."""
    import hashlib

    frozen: list[PreservationDigestRecord] = [
        {
            'source': entry.get('source'),
            'preservation_class': entry.get('preservation_class'),
            'warnings': list(entry.get('warnings') or ()),
        }
        for entry in plan.get('entries', ())
    ]
    return hashlib.sha256(
        json.dumps(frozen, sort_keys=True).encode('utf-8')
    ).hexdigest()


@trace_span("review.validation", detail=False)
def verify_plan(plan: ReviewPlan) -> None:
    if not plan['entries']: raise ValueError('No selected images.')
    verify_dependencies(plan)
    if 'preservation_digest' in plan:
        if plan['preservation_digest'] != _preservation_approval_digest(plan):
            raise ValueError(
                'Approved preservation disclosures or classification changed; '
                'review a fresh plan.'
            )
    for entry in plan['entries']:
        if (
            plan.get('operation') == 'compress'
            and entry.get('status') == 'skip'
        ):
            if (
                plan.get('config', {}).get('collision_policy') != 'skip'
                or entry.get('target')
                or 'publication' in entry
                or 'destination' in entry
                or not entry.get('skip_reason')
                or identity(entry['source']) != entry.get('identity')
            ):
                raise ValueError('Invalid skipped Compression entry.')
            continue

        verify_entry(entry)
        if 'preservation_class' in entry:
            expected_class = classify_preservation(
                blocked=False,
                warnings=entry.get('warnings') or (),
            )
            if entry['preservation_class'] != expected_class:
                raise ValueError(
                    'Reviewed preservation class does not match warnings: '
                    + entry['source']
                )


class FrameInspectionCache:
    """Bounded, thread-safe, invocation-private frame inspection cache.

    Stores immutable, source-identity-bound frame geometry and orientation
    observations in memory for the lifetime of a single workflow invocation.
    Entries never persist to disk and never substitute for execution-time
    validation or operation-specific preservation checks.
    """

    def __init__(self, *, max_entries=10000, max_frames=100000):
        max_entries = int(max_entries)
        max_frames = int(max_frames)
        if max_entries <= 0:
            raise ValueError("Invalid frame cache entry limit")
        if max_frames <= 0:
            raise ValueError("Invalid frame cache frame limit")

        from collections import OrderedDict
        from threading import Lock

        self.max_entries = max_entries
        self.max_frames = max_frames
        self._entries = OrderedDict()
        self._lock = Lock()
        self._total_frames = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def __len__(self):
        with self._lock:
            return len(self._entries)

    @property
    def total_frames(self):
        with self._lock:
            return self._total_frames

    def get(self, source, source_stamp):
        stamp_key = tuple(source_stamp)
        with self._lock:
            entry = self._entries.get(source)
            if entry is None:
                self.misses += 1
                return None
            cached_stamp, records = entry
            if cached_stamp != stamp_key:
                self._entries.pop(source, None)
                self._total_frames -= len(records)
                self.misses += 1
                return None
            self._entries.move_to_end(source)
            self.hits += 1
            return records

    def put(self, source, source_stamp, records):
        stamp_key = tuple(source_stamp)
        records = tuple(tuple(record) for record in records)
        frame_count = len(records)
        if frame_count > self.max_frames:
            return False

        with self._lock:
            previous = self._entries.pop(source, None)
            if previous is not None:
                self._total_frames -= len(previous[1])

            self._entries[source] = (stamp_key, records)
            self._total_frames += frame_count

            while self._entries and (
                len(self._entries) > self.max_entries
                or self._total_frames > self.max_frames
            ):
                _, (_, evicted_records) = self._entries.popitem(last=False)
                self._total_frames -= len(evicted_records)
                self.evictions += 1

        return True

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._total_frames = 0


def cached_frame_inspection(
    source, cache=None, *, include_records=False
):
    """Reuse identity-bound frame geometry and orientation observations.

    Review geometry requires source observations, not a second
    complete pixel decode. Execution retains independent full
    decoding and output verification.

    Cache entries are stored in memory only, private to the current
    invocation, and never substitute for operation-specific
    preservation checks.
    """
    from kim_process import ProcessCancelled, check_source
    from kim_image_encoding import inspect_protected_image

    checkpoint()

    if cache is not None and not isinstance(cache, FrameInspectionCache):
        raise TypeError(
            "Frame inspection cache must be a FrameInspectionCache or None"
        )

    source = logical_absolute(source)
    source_stamp = identity(source)
    token = tuple(source_stamp[:5])

    check_source(Path(source), token)

    def validated_records(records):
        if not isinstance(records, (list, tuple)) or not records:
            raise ValueError("Missing image observations")

        if len(records) > 10000:
            raise ValueError("Excessive source frame count")

        checked = []

        for record in records:
            if (
                not isinstance(record, (list, tuple))
                or len(record) != 4
            ):
                raise ValueError("Invalid image observation")

            coder, width, height, orientation = record

            if (
                not isinstance(coder, str)
                or not coder
                or type(width) is not int
                or type(height) is not int
                or not 0 < width <= 100000
                or not 0 < height <= 100000
                or orientation not in (
                    "Undefined",
                    "TopLeft", "TopRight",
                    "BottomRight", "BottomLeft",
                    "LeftTop", "RightTop",
                    "RightBottom", "LeftBottom",
                )
            ):
                raise ValueError("Invalid frame geometry")

            checked.append(
                (coder, width, height, orientation)
            )

        return tuple(checked)

    observed = cache.get(source, source_stamp) if cache is not None else None

    if observed is None:
        checkpoint()

        # Fast protected inspection for all supported
        # representations. Preserve explicit fallback to
        # complete decoding where header inspection cannot
        # establish the required frame observations.
        try:
            observed = validated_records(list(
                inspect_protected_image(
                    Path(source),
                    token,
                    include_orientation=True,
                    timeout=60,
                )
            ))
        except ProcessCancelled:
            raise
        except (ValueError, OSError):
            observed = validated_records(list(
                inspect_protected_image(
                    Path(source),
                    token,
                    include_orientation=True,
                    full_decode=True,
                    timeout=60,
                )
            ))

        if identity(source) != source_stamp:
            raise ValueError(
                "Source changed during frame inspection"
            )

        if cache is not None:
            cache.put(source, source_stamp, observed)

    if identity(source) != source_stamp:
        raise ValueError(
            "Source changed since frame inspection"
        )

    if include_records:
        return tuple(source_stamp), observed

    lines = [
        f"{width} {height} {orientation}"
        for coder, width, height, orientation in observed
    ]

    return tuple(source_stamp), lines


def planning_timing(message, started):
    import os
    import time

    if os.environ.get("KIMNG_RESIZE_TIMING") == "1":
        message = (
            f"Resize timing: {message}: "
            f"{time.monotonic() - started:.3f}s"
        )

        print(message, file=sys.stderr, flush=True)

        path = os.environ.get("KIMNG_RESIZE_TIMING_FILE")

        if path:
            try:
                flags = (
                    os.O_WRONLY | os.O_APPEND |
                    os.O_CREAT | os.O_NOFOLLOW
                )

                fd = os.open(path, flags, 0o600)

                with os.fdopen(fd, "a") as stream:
                    stream.write(message + "\n")

            except OSError:
                pass



def resize_image_geometry(width, height, geometry):
    """Compute Resize geometry through the authoritative planner."""
    import time
    from kim_image_encoding import planned_geometry

    key = (int(width), int(height), geometry)
    if os.environ.get("KIMNG_RESIZE_TIMING") == "1":
        started = time.monotonic()
        result = planned_geometry(*key)
        planning_timing(f"geometry {width}x{height} to {geometry}", started)
        return result
    return planned_geometry(*key)

def classified_approval_plan(
    operation, policy, config, records, identities, destinations
):
    """Authorize the actionable subset of a completed review.

    Excluded entries are report-only. Resize can authorize
    independent eligible images when other images are blocked.
    Other consumers retain their existing approval policy.
    """
    if policy not in ('create', 'overwrite'):
        raise ValueError('Invalid reviewed output policy.')

    plan = dict(
        operation=operation,
        policy=policy,
        config=dict(config),
        total=len(records),
        entries=[],
        excluded_entries=[],
    )

    sources = set()
    source_keys = set()
    target_keys = set()

    for source, target, status, note in records:
        source = approved_path(plan, source)
        source_key = physical_target_key(source)

        if source in sources or source_key in source_keys:
            raise ValueError('Duplicate reviewed source: ' + source)

        sources.add(source)
        source_keys.add(source_key)

        if status == 'Blocked' and operation == 'resize':
            if target:
                raise ValueError('Blocked entry has an output target.')
            continue

        if status not in (FULL, PARTIAL, 'Skipped'):
            raise ValueError('Blocked or invalid reviewed entry: ' + source)

        stamp = identities.get(source)

        if stamp is None or identity(source) != list(stamp):
            raise ValueError('Source changed since review: ' + source)

    for source, target, status, note in records:
        source = approved_path(plan, source)
        if status == 'Blocked' and operation == 'resize':
            if target:
                raise ValueError('Blocked entry has an output target.')

            plan['excluded_entries'].append(dict(
                source=source,
                status='error',
                reason=note,
            ))
            continue

        stamp = list(identities[source])

        if status == 'Skipped':
            if target:
                raise ValueError('Skipped entry has an output target.')

            plan['excluded_entries'].append(dict(
                source=source,
                identity=stamp,
                status='skip',
                reason=note,
            ))
            continue

        if not target:
            raise ValueError('Ready entry has no output target.')

        target = approved_path(plan, target)
        key = physical_target_key(target)

        if key in target_keys:
            raise ValueError('Duplicate approved output: ' + target)

        target_keys.add(key)

        destination = destinations.get(source)

        if destination is None:
            raise ValueError('Missing reviewed destination: ' + source)

        if target_snapshot(target) != destination:
            raise ValueError('Destination changed since review: ' + target)

        if policy == 'create':
            if key in source_keys or destination['entry'] is not None:
                raise ValueError('Unsafe approved output: ' + target)
        elif target != source or destination['entry'] != stamp:
            raise ValueError('Invalid original replacement: ' + target)

        if status == PARTIAL and not note:
            raise ValueError('Missing reviewed preservation disclosure: ' + source)
        plan['entries'].append(dict(
            source=source,
            target=target,
            identity=stamp,
            destination=destination,
            status='change',
            publication=policy,
            preservation_class=status,
            warnings=[note] if status == PARTIAL else [],
        ))

    if not plan['entries']:
        raise ValueError('No actionable changes to approve.')

    plan['preservation_digest'] = _preservation_approval_digest(plan)
    verify_plan(plan)
    return plan


def classified_plan_inventory(plan, operation, policy, config, sources):
    """Validate the final review against the requesting invocation."""
    if operation == 'resize' and 'preservation_digest' not in plan:
        raise ValueError('Missing reviewed preservation disclosures; review a fresh plan.')

    if (
        plan.get('operation') != operation
        or plan.get('policy') != policy
        or plan.get('config') != config
    ):
        raise ValueError('Approved operation parameters do not match.')

    entries = plan['entries']
    excluded = plan['excluded_entries']

    selected = [approved_path(plan, source) for source in sources]
    inventory = [entry['source'] for entry in entries + excluded]

    if (
        not entries
        or len(selected) != len(set(selected))
        or len(inventory) != len(set(inventory))
        or set(selected) != set(inventory)
        or plan.get('total') != len(selected)
    ):
        raise ValueError('Incomplete or inconsistent approved inventory.')

    if any(
        entry.get('status') != 'change'
        or entry.get('publication') != policy
        for entry in entries
    ):
        raise ValueError('Unexpected actionable entry.')

    allowed_excluded = (
        ('skip', 'error') if operation == 'resize' else ('skip',)
    )

    if any(
        entry.get('status') not in allowed_excluded
        for entry in excluded
    ):
        raise ValueError('Unexpected excluded entry.')

    records = [
        (
            entry['source'],
            entry['target'],
            classify_preservation(
                blocked=False,
                warnings=entry.get('warnings') or (),
            ),
            '; '.join(str(w) for w in (entry.get('warnings') or ())),
        )
        for entry in entries
    ] + [
        (
            entry['source'],
            '',
            BLOCKED if entry['status'] == 'error' else 'Skipped',
            entry.get('reason', ''),
        )
        for entry in excluded
    ]

    identities = {
        entry['source']: entry['identity']
        for entry in entries + excluded
        if entry['status'] != 'error'
    }

    destinations = {
        entry['source']: entry['destination']
        for entry in entries
    }

    classified_approval_plan(
        operation, policy, config, records, identities, destinations
    )

    actionable = {entry['source']: entry for entry in entries}
    fields = []

    for source in selected:
        if source in actionable:
            fields.extend([
                source, 'change', actionable[source]['target']
            ])
        else:
            fields.extend([source, 'skip', ''])

    return fields


def reviewed_inventory(plan, operation, policy, config, sources):
    """Match the full model to the current request before taking any subset."""
    if (plan.get('operation'), plan.get('policy'), plan.get('config')) != (operation, policy, config):
        raise ValueError('The reviewed settings changed.')
    entries = plan['entries']
    selected = list(map(str, sources))
    if (plan.get('total') != len(selected) or len(selected) != len(set(selected))
            or [entry['source'] for entry in entries] != selected):
        raise ValueError('The reviewed selection changed.')
    if any(entry['status'] not in ('change', 'skip', 'error') for entry in entries):
        raise ValueError('The review contains an unresolved image.')
    if not any(entry['status'] == 'change' for entry in entries):
        raise ValueError('No actionable changes to approve.')
    return [entry for entry in entries if entry['status'] == 'error']


def exclusion_eligible(operation, config, entry):
    reason = entry.get('rejection_reason')
    if operation == 'rename':
        return config.get('method') == 'exifdate' and reason == 'missing_embedded_date'
    return operation in ('strip', 'copyright', 'date') and reason == 'ineligible_metadata'


def approve_reviewed_subset(plan, operation, policy, config, sources, excluded, *, seeds=None):
    blocked = reviewed_inventory(plan, operation, policy, dict(config, policy=policy), sources)
    if set(excluded) != {entry['source'] for entry in blocked}:
        raise ValueError('Review the blocked images before applying changes.')
    for entry in blocked:
        if (not exclusion_eligible(operation, config, entry)
                or identity(entry['source']) != entry.get('identity')):
            raise ValueError('An unresolved source or destination blocks this review.')
    if operation in ('strip', 'copyright', 'date') and policy == 'create':
        if seeds is None or len(seeds) != len(sources):
            raise ValueError('The selected images and destination seeds do not match.')
        reserved = DestinationReservations()
        for entry, seed in zip(plan['entries'], seeds):
            if entry['status'] == 'change':
                target = allocate(entry['source'], seed, policy, reserved, '-',
                                  preserve_alias=operation in ('strip', 'copyright'))
                if target != entry['target']:
                    raise ValueError('The reviewed filename or destination changed.')
            elif entry['status'] == 'skip':
                reserved.add(physical_target_key(entry['source']) if operation in ('strip', 'copyright')
                             else entry['source'])
    targets = set()
    selected_keys = {physical_target_key(path) for path in sources}
    for entry in plan['entries']:
        if entry['status'] != 'change':
            continue
        source, target = entry['source'], entry['target']
        key = physical_target_key(target)
        if key in targets:
            raise ValueError('Two images have the same approved output.')
        targets.add(key)
        if policy == 'overwrite' and operation != 'rename':
            if target != source or entry['publication'] != 'overwrite':
                raise ValueError('Original modification does not match the reviewed source.')
        elif entry['publication'] != 'create' or entry['destination']['entry'] is not None or key in selected_keys:
            raise ValueError('An approved output is already occupied.')
        if operation in ('rename', 'strip', 'copyright'):
            directory = config.get('directory') if policy == 'create' or operation == 'rename' else None
            parent = Path(directory or Path(source).parent)
            if Path(target).parent != parent:
                raise ValueError('The output is outside the reviewed destination.')
    approved = dict(plan, entries=[entry for entry in plan['entries'] if entry['status'] != 'error'],
                    excluded_entries=blocked)
    approved['preservation_digest'] = _preservation_approval_digest(approved)
    verify_plan(approved)
    return approved


def convert_approval_plan(plan):
    """Construct the exact authorized independent conversion subset."""
    import copy

    if plan.get('operation') != 'convert' or plan.get('policy') != 'create':
        raise ValueError('Expected an independent create-only conversion.')

    approved = copy.deepcopy(plan)

    entries = plan['entries']

    if any(
        entry['status'] not in ('change', 'skip', 'error')
        for entry in entries
    ):
        raise ValueError('Unexpected conversion review state.')

    approved['excluded_entries'] = [
        {
            'source': entry['source'],
            'status': entry['status'],
            'reason': entry.get('error') or entry.get(
                'skip_reason', 'No conversion required'
            ),
        }
        for entry in entries
        if entry['status'] != 'change'
    ]

    approved['entries'] = [
        entry for entry in approved['entries']
        if entry['status'] == 'change'
    ]

    if not approved['entries']:
        raise ValueError('No eligible images to convert.')

    # An output must not alias any selected source, even
    # when that source is excluded from execution.
    selected_paths = {
        physical_target_key(entry['source'])
        for entry in entries
        if entry.get('identity')
    }

    selected_identities = {
        tuple(entry['identity'][:2])
        for entry in entries
        if entry.get('identity')
    }

    targets = set()

    for entry in approved['entries']:
        if entry.get('publication') != 'create':
            raise ValueError('Unexpected replacement authorization.')

        target = entry['target']
        target_key = physical_target_key(target)

        if target_key in selected_paths or target_key in targets:
            raise ValueError('Unsafe approved conversion target: ' + target)

        destination = entry.get('destination', {}).get('entry')

        if destination and tuple(destination[:2]) in selected_identities:
            raise ValueError('Destination aliases a selected original.')

        targets.add(target_key)

    approved['preservation_digest'] = _preservation_approval_digest(approved)
    verify_plan(approved)
    return approved


def save_plan(path,plan):
    verify_plan(plan); Path(path).write_text(json.dumps(plan,ensure_ascii=True))


# Lazy Qt imports keep publication guards usable without constructing a GUI.
@lru_cache(maxsize=1)
def review_row_style(table, row, skipped):
    """Give skipped rows a palette-derived muted appearance."""
    if not skipped:
        return

    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QBrush, QPalette

    palette = QApplication.palette()

    foreground = QBrush(
        palette.color(QPalette.Disabled, QPalette.Text)
    )

    background = QBrush(
        palette.color(QPalette.AlternateBase)
    )

    for column in range(table.columnCount()):
        item = table.item(row, column)

        if item is not None:
            item.setForeground(foreground)
            item.setBackground(background)


def svg_review_thumbnail(path, size):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from kim_svg import conversion_raster

    expected = identity(path)
    with inspection_path(path) as (_, fd):
        _, _, payload = conversion_raster(path, fd)
    image = QImage.fromData(payload, 'PNG')
    if image.isNull() or identity(path) != expected:
        raise ValueError('SVG preview is invalid or the source changed')
    return image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation), expected


def review_icon(image, skipped):
    from PySide6.QtGui import QIcon, QPixmap, QPainter
    from PySide6.QtCore import Qt

    if image is None or image.isNull():
        return QIcon()

    pixmap = QPixmap.fromImage(image)
    if pixmap.isNull():
        return QIcon()

    if not skipped:
        return QIcon(pixmap)

    result = QPixmap(pixmap.size())
    result.fill(Qt.transparent)

    painter = QPainter(result)
    try:
        painter.setOpacity(0.45)
        painter.drawPixmap(0, 0, pixmap)
    finally:
        painter.end()

    return QIcon(result)


def fit_review_table(table, maximum_rows=6):
    """Fit small selections, scroll larger selections."""
    count = min(table.rowCount(), maximum_rows)

    height = (
        table.horizontalHeader().height()
        + 2 * table.frameWidth()
        + 12
        + sum(
            table.rowHeight(row)
            for row in range(count)
        )
    )

    table.setFixedHeight(max(94, height))
    return table.height()


STRIP_MODE_LABELS = {
    'gps': 'GPS location metadata',
    'ai': 'AI metadata',
    'all': 'All metadata',
}

STRIP_MODE_EXPLANATIONS = {
    'gps': (
        'Removes supported embedded EXIF/XMP GPS coordinates and IPTC location fields. '
        'Keeps other metadata, ICC profiles, EXIF orientation, sidecar files, and filesystem timestamps. '
        'Unrecognized location fields may remain.'
    ),
    'ai': (
        'Removes supported IPTC/XMP AI-generation tags and recognized AI DigitalSourceType values. '
        'Keeps other metadata, ICC profiles, EXIF orientation, sidecar files, and filesystem timestamps. '
        'Unrecognized provenance and signed Content Credentials may remain.'
    ),
    'all': (
        'Removes descriptive EXIF, IPTC, XMP, and comment metadata, including capture dates and rights. '
        'Keeps ICC profiles, EXIF orientation, sidecar files, and filesystem timestamps. '
        'Signed Content Credentials may remain.'
    ),
}

STRIP_MODE_SHORT_NOTES = {
    'gps': 'Remove supported GPS and location metadata. Other metadata and originals are preserved.',
    'ai': 'Remove supported AI-generation metadata. Unrecognized provenance may remain.',
    'all': 'Remove all supported metadata, including GPS, capture dates and rights. Preserve color profiles, orientation and filesystem timestamps.',
}


def conversion_display_format(value):
    """Display image format names independently of filename suffixes."""
    name = str(value or 'Image').upper()

    return {
        'JPG': 'JPEG',
        'JPE': 'JPEG',
        'JFIF': 'JPEG',
        'TIF': 'TIFF',
        'JP2': 'JPEG 2000',
    }.get(name, name)


def conversion_encoder_suffix(config):
    from kim_image_encoding import (
        TIFF_COMPRESSION_CHOICES, conversion_png_depth, conversion_tiff_mode,
        conversion_webp_settings, conversion_jxl_settings,
    )

    from kim_image_encoding import conversion_heif_settings
    heif = conversion_heif_settings(config)
    if heif:
        quality, speed, depth = heif
        label = 'speed' if config['format'].lower() == 'avif' else 'preset'
        return f' (Lossy, quality {quality}, {label} {speed}, {depth}-bit)'
    jxl_mode, quality, effort = conversion_jxl_settings(config)
    if jxl_mode == 'lossless':
        return f' (Lossless, effort {effort})'
    if jxl_mode == 'lossy':
        return f' (Lossy, quality {quality}, effort {effort})'
    webp_mode, quality = conversion_webp_settings(config)
    if webp_mode == 'lossless':
        return ' (Lossless)'
    if webp_mode == 'lossy':
        return ' (Lossy, quality ' + quality + ')'

    depth = conversion_png_depth(config)
    if depth != 'auto':
        return ' (' + depth + '-bit)'

    mode = conversion_tiff_mode(config)
    if mode == 'auto':
        return ''
    label = next(label for label, value in TIFF_COMPRESSION_CHOICES if value == mode)
    return ' (' + label + ')'


def conversion_action_text(input_format, output_format, config=None):
    original = conversion_display_format(input_format)
    planned = conversion_display_format(output_format)

    suffix = conversion_encoder_suffix(config) if config is not None else ''
    if original == planned and not suffix:
        return 'Already ' + planned

    planned += suffix
    return original + ' → ' + planned


def format_plan_row(entry, mode):
    """Summarize each inspected metadata operation for Review Changes."""
    status = entry['status']
    source_name = Path(entry['source']).name

    if status == 'error':
        return [
            source_name,
            'No output',
            'Unavailable',
            'No change',
            'Blocked',
        ]

    if status == 'skip':
        return [
            source_name,
            'No output',
            'None detected',
            'No change',
            'Skipped',
        ]

    planned_name = (
        Path(entry['target']).name
        if entry.get('target')
        else 'No output'
    )

    categories = list(entry.get('detected_categories') or ())
    if categories:
        metadata_found = ', '.join(categories)
    elif mode == 'all':
        retained = list(entry.get('retained_categories') or ())
        metadata_found = (
            'Only ' + ', '.join(retained) + ' (kept)'
            if retained else 'No recognized tags'
        )
    else:
        metadata_found = 'No recognized tags'

    action = 'Remove'

    return [
        source_name,
        planned_name,
        metadata_found,
        action,
        'Ready',
    ]



def confirm_frozen_review(parent, plan, action, revalidate):
    """Require final approval of an existing, immutable reviewed plan."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QLabel,
        QPlainTextEdit, QTableWidget, QTableWidgetItem,
        QHeaderView, QAbstractItemView, QSizePolicy,
    )
    from kim_review_ui import review_buttons

    dialog = QDialog(parent)
    dialog.setWindowTitle('KIMng - ' + action + ' - Review Changes')
    layout = QVBoxLayout(dialog)

    entries = plan['entries']
    ready = sum(e['status'] == 'change' for e in entries)
    skipped = sum(e['status'] == 'skip' for e in entries)
    blocked = sum(e['status'] == 'error' for e in entries)

    summary = QLabel(
        f'{ready} Ready; {skipped} Skipped; {blocked} Blocked.'
    )
    summary.setWordWrap(True)
    layout.addWidget(summary)

    policy = QLabel(
        'Originals untouched.'
        if plan['policy'] == 'create'
        else 'Selected originals will be changed.'
    )
    layout.addWidget(policy)

    table = QTableWidget(len(entries), 4, dialog)
    table.setHorizontalHeaderLabels([
        'Original', 'Planned', 'Destination', 'Status'
    ])
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setWordWrap(False)
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    header.setSectionResizeMode(1, QHeaderView.Stretch)
    header.setSectionResizeMode(2, QHeaderView.Stretch)
    header.setSectionResizeMode(3, QHeaderView.ResizeToContents)

    status_names = {
        'change': 'Ready',
        'skip': 'Skipped',
        'error': 'Blocked',
    }

    for row, entry in enumerate(entries):
        target = (
            entry.get('target')
            if entry['status'] == 'change'
            else None
        )

        values = (
            Path(entry['source']).name,
            Path(target).name if target else 'No output',
            str(Path(target).parent) if target else '',
            status_names.get(entry['status'], entry['status']),
        )

        tooltips = (
            entry['source'],
            target or 'No output',
            str(Path(target).parent) if target else '',
            values[3],
        )

        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setToolTip(str(tooltips[column]))
            table.setItem(row, column, item)

    layout.addWidget(table, 1)

    detail_lines = []

    for entry in entries:
        if entry.get('error'):
            detail_lines.append(
                entry['source'] + ': ' + entry['error']
            )

        for warning in entry.get('warnings') or ():
            detail_lines.append(
                entry['source'] + ': ' + str(warning)
            )

    details = QPlainTextEdit(dialog)
    details.setReadOnly(True)
    details.setPlainText(chr(10).join(detail_lines))
    details.setMaximumHeight(120)
    details.hide()

    from PySide6.QtWidgets import QPushButton

    details_button = QPushButton('Show details', dialog)
    details_button.setAutoDefault(False)
    details_button.setCheckable(True)
    details_button.setEnabled(bool(detail_lines))

    def toggle_details(visible):
        details.setVisible(visible)
        details_button.setText(
            'Hide details' if visible else 'Show details'
        )

    details_button.toggled.connect(toggle_details)
    layout.addWidget(details_button, 0, Qt.AlignLeft)
    layout.addWidget(details)

    error = QLabel()
    error.setWordWrap(True)
    error.hide()
    layout.addWidget(error)

    buttons = QHBoxLayout()

    def approve():
        try:
            revalidate()
        except Exception as exc:
            apply.setEnabled(False)
            error.setText(
                str(exc) + '. Return and review the updated plan.'
            )
            error.show()
            return

        dialog.accept()

    apply, _, _ = review_buttons(
        buttons,
        approve,
        dialog.reject,
        back=lambda: dialog.done(131),
    )

    apply.setEnabled(ready > 0 and blocked == 0)
    layout.addLayout(buttons)

    dialog.resize(980, 490)
    return dialog.exec()


def qt_classes():
    from PySide6.QtCore import QThread,Signal,Qt,QSize,QTimer
    from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,
                                  QDialog,QComboBox,QPlainTextEdit,QSizePolicy)

    from kim_review_ui import (DestinationControls, clamp_review_geometry, remember_dialog_size,
                               review_buttons, review_title, ReviewTableControls,
                               REVIEW_ENTRY_ROLE, REVIEW_STATUS_ROLE,
                               RecipeReviewSummary, configure_review_columns,
                               save_review_columns)

    class PreviewView(QWidget):
        def __init__(self,parent=None):
            super().__init__(parent); layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
            self.summary=QLabel('Inspecting selected images…'); self.summary.setTextFormat(Qt.PlainText); self.summary.setWordWrap(True); layout.addWidget(self.summary)
            self.recipe_summary = RecipeReviewSummary(self)
            layout.addWidget(self.recipe_summary)
            self._review_column_operation = None

            self.table=QTableWidget(0,5); self.table.setWordWrap(False); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            self.table_controls = ReviewTableControls(self.table, self)
            self.table_controls.setEnabled(False)
            layout.addWidget(self.table_controls)
            layout.addWidget(self.table)
            self.table.setIconSize(QSize(84, 64))

            self.rights_issue = QLabel(self)
            self.rights_issue.setWordWrap(True)
            self.rights_issue.setTextFormat(Qt.PlainText)
            self.rights_issue.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            self.rights_issue.setMinimumHeight(0)
            self.rights_issue.setMaximumHeight(160)
            self.rights_issue.setAlignment(
                Qt.AlignLeft | Qt.AlignVCenter
            )
            self.rights_issue.hide()
            layout.addWidget(self.rights_issue)

            self.table.itemSelectionChanged.connect(
                self.show_rights_issue
            )

            self.impact_details = QPlainTextEdit(self)
            self.impact_details.setReadOnly(True)
            metrics = self.impact_details.fontMetrics()
            self.impact_details.setMinimumHeight(
                metrics.lineSpacing() * 3 + 16
            )
            self.impact_details.setMaximumHeight(
                metrics.lineSpacing() * 6 + 24
            )
            self.impact_details.setPlaceholderText(
                'Select an image to review conversion impacts.'
            )
            from PySide6.QtWidgets import QPushButton

            self.impact_details_button = QPushButton(
                'Show details', self
            )
            self.impact_details_button.setAutoDefault(False)
            self.impact_details_button.setCheckable(True)
            self.impact_details_button.hide()

            layout.addWidget(
                self.impact_details_button, 0, Qt.AlignLeft
            )

            layout.addWidget(self.impact_details)
            self.impact_details.hide()

            self.impact_details_button.toggled.connect(
                self.toggle_impact_details
            )

            self.plan = None
            self._conversion_rows = []
            self.table.itemSelectionChanged.connect(
                self.show_conversion_impacts
            )

            self._progressive_items = None
            self._progressive_context = None

            from kim_image_cache import OriginalImageCache
            from kim_review_ui import InventoryThumbnailScheduler

            self._original_cache = OriginalImageCache()
            self._thumbnail_source_role = Qt.UserRole + 3

            def _render_review_thumbnail(path, _payload):
                if Path(path).suffix.lower() == '.svg':
                    return svg_review_thumbnail(path, QSize(84, 64))
                expected = tuple(identity(path))
                image = self._original_cache.thumbnail(
                    path, expected[:5], QSize(84, 64)
                )
                if tuple(identity(path)) != expected:
                    raise ValueError('Image changed during preview')
                return image, expected

            def _apply_review_thumbnail(path, item, value, error):
                if value is not None:
                    image, stamp = value
                    if image is not None and not image.isNull():
                        try:
                            if tuple(identity(path)) != tuple(stamp):
                                raise ValueError('Image changed during preview')
                            skipped = item.data(REVIEW_STATUS_ROLE) == 'skip'
                            strip_review = bool(
                                self.plan and self.plan.get('operation') == 'strip'
                            )
                            item.setIcon(
                                review_icon(image, skipped and not strip_review)
                            )
                            trace_milestone("gui.first_preview_ready")
                        except (OSError, ValueError) as exc:
                            item.setToolTip(
                                item.toolTip()
                                + chr(10)
                                + 'Preview unavailable: '
                                + str(exc)
                            )
                elif error:
                    item.setToolTip(
                        item.toolTip()
                        + chr(10)
                        + 'Preview unavailable: '
                        + error
                    )
                return True

            self._thumbnail_scheduler = InventoryThumbnailScheduler(
                self.table,
                self,
                render_fn=_render_review_thumbnail,
                apply_fn=_apply_review_thumbnail,
                key_fn=lambda item: item.data(self._thumbnail_source_role),
                buffer=2,
                fallback_rows=6,
                interval_ms=20,
            )

            self.table.horizontalHeader().sortIndicatorChanged.connect(
                self.resume_thumbnails
            )
            self.table.model().layoutChanged.connect(
                self.resume_thumbnails
            )

            for control in self.table_controls.findChildren(QComboBox):
                control.currentIndexChanged.connect(
                    self.resume_thumbnails
                )


        def toggle_impact_details(self, expanded):
            self.impact_details_button.setText(
                'Hide details' if expanded else 'Show details'
            )
            if self.plan and self.plan.get('operation') == 'strip':
                self.show_strip_details()
            else:
                self.show_conversion_impacts()

        def show_strip_details(self):
            if not self.plan or self.plan.get('operation') != 'strip':
                self.impact_details.clear()
                self.impact_details.hide()
                return

            lines = []
            for entry in self.plan.get('entries', ()):
                name = Path(entry['source']).name
                if entry.get('status') == 'error':
                    reason = entry.get('error') or 'Cannot inspect this file.'
                    lines.append(f'{name}: Blocked — {reason}')
                for warning in entry.get('warnings') or ():
                    lines.append(f'{name}: Warning — {warning}')

            has_details = bool(lines)
            self.impact_details_button.setVisible(True)
            self.impact_details_button.setEnabled(has_details)
            expanded = has_details and self.impact_details_button.isChecked()
            self.impact_details.setVisible(expanded)
            if has_details:
                self.impact_details.setPlainText('\n'.join(lines))
            else:
                self.impact_details.clear()

        def show_conversion_impacts(self):
            if not self.plan or not self._conversion_rows:
                self.impact_details.clear()
                self.impact_details.hide()
                return

            operation = self.plan.get('operation')

            if operation not in ('convert', 'webexport'):
                self.impact_details.hide()
                return

            item = self.table.item(
                self.table.currentRow(), 0
            )

            if item is None:
                self.impact_details.clear()
                self.impact_details.hide()
                return

            entry_index = item.data(REVIEW_ENTRY_ROLE)

            if (
                not isinstance(entry_index, int)
                or not 0 <= entry_index < len(
                    self.plan['entries']
                )
            ):
                self.impact_details.clear()
                self.impact_details.hide()
                return

            entry = self.plan['entries'][entry_index]
            status = entry['status']

            notes = list(entry.get('warnings', []))
            if operation == 'convert' and status in ('skip', 'error'):
                notes = []

            batch_notes = []

            if operation == 'convert':
                from collections import Counter

                warning_counts = Counter(
                    warning
                    for image_entry in self.plan['entries']
                    if image_entry.get('status') == 'change'
                    for warning in set(
                        image_entry.get('warnings', [])
                    )
                )

                for warning, count in warning_counts.most_common():
                    if count > 1:
                        batch_notes.append(
                            f'{count} images: {warning}'
                        )

                # Repeated warnings are already represented
                # in the batch-level section.
                notes = [
                    warning for warning in notes
                    if warning_counts[warning] <= 1
                ]


            if status == 'pending':
                notes = ['Waiting for source inspection.']

            elif status == 'skip':
                notes.insert(
                    0,
                    'Skipped: ' + (
                        entry.get('skip_reason')
                        or 'No applicable change'
                    )
                )

            elif status == 'error':
                notes.insert(
                    0,
                    'Blocked: ' + (
                        entry.get('error')
                        or 'Source inspection failed'
                    )
                )

            if (
                not notes
                and not batch_notes
                and operation == 'convert'
            ):
                notes = [
                    'No additional conversion impacts identified '
                    'from inspected source information. '
                    'Final output verification still applies.'
                ]

            visible = bool(notes or batch_notes) and (
                operation == 'convert'
                or status in ('error', 'skip')
                or bool(entry.get('warnings'))
            )

            self.impact_details_button.show()
            expanded = self.impact_details_button.isChecked()

            self.impact_details.setVisible(
                visible and expanded
            )

            if visible:
                if operation == 'convert':
                    detail_lines = []

                    if batch_notes:
                        detail_lines.extend(
                            ['Batch conversion impacts:']
                            + batch_notes
                            + ['']
                        )

                    detail_lines.extend([
                        'Selected image: ' + Path(entry['source']).name,
                        'Source: ' + str(entry['source']),
                    ])

                    target = entry.get('target')

                    if status in ('skip', 'error'):
                        detail_lines.append('Planned output: No output')
                    elif target and status == 'change':
                        detail_lines.append(
                            'Planned output: ' + str(target)
                        )

                    if notes:
                        detail_lines.extend([''] + notes)

                    self.impact_details.setPlainText(
                        '\n'.join(detail_lines)
                    )
                else:
                    self.impact_details.setPlainText(
                        Path(entry['source']).name
                        + '\n'
                        + '\n'.join(notes)
                    )
            else:
                self.impact_details.clear()


        def cancel_thumbnails(self):
            """Clear item index and invalidate pending results before clearing rows."""
            self._thumbnail_scheduler.reset_inventory()

        def shutdown_thumbnails(self):
            """Finish the single active protected read before destruction."""
            self._thumbnail_scheduler.shutdown()

        def resume_thumbnails(self, *_):
            self._thumbnail_scheduler.schedule()

        def show_rights_issue(self):
            if (
                self.plan is None
                or self.plan['operation'] != 'copyright'
            ):
                return

            row = self.table.currentRow()

            def cell(column):
                item = (
                    self.table.item(row, column)
                    if row >= 0 else None
                )
                return item.text() if item else ''

            source_item = (
                self.table.item(row, 0)
                if row >= 0 else None
            )

            if source_item is None:
                self.rights_issue.hide()
                return

            field = cell(1)
            proposed = cell(3)
            status = cell(4)

            source = source_item.data(Qt.UserRole + 2)

            entry = next(
                (
                    item
                    for item in self.plan['entries']
                    if item['source'] == source
                ),
                None,
            )

            if entry is None:
                self.rights_issue.hide()
                return

            field_lower = field.casefold()

            if field_lower.startswith('creator'):
                key, friendly = 'creator', 'Creator'
            elif field_lower.startswith('copyright'):
                key, friendly = 'notice', 'Copyright'
            elif field_lower.startswith('usage'):
                key, friendly = 'rights', 'Usage terms'
            else:
                key, friendly = None, field or 'Metadata'

            target = entry.get('target')
            config = self.plan['config']

            if status == 'Blocked':
                explanation = (
                    'Blocked: ' +
                    str(
                        entry.get('error')
                        or entry.get('skip_reason')
                        or 'The image cannot be processed safely.'
                    )
                )

            elif status == 'Skipped':
                explanation = (
                    friendly +
                    ': Unchanged. No update is needed '
                    'for this metadata field.'
                )

            elif status == 'Ready':
                if proposed == 'Set':
                    explanation = (
                        'Set the ' + friendly +
                        ' metadata field'
                    )
                elif proposed == 'Replace':
                    explanation = (
                        'Replace the existing ' +
                        friendly + ' metadata field'
                    )
                else:
                    explanation = (
                        'Update the ' + friendly +
                        ' metadata field'
                    )

                if ' (' in field and field.endswith(')'):
                    representation = field.rsplit(
                        ' (', 1
                    )[1][:-1]
                    explanation += ' in ' + representation

                value = (
                    str(config.get(key, ''))
                    if key else ''
                )

                if value:
                    if '{YEAR}' in value:
                        explanation += (
                            '. The {YEAR} placeholder will '
                            'be resolved using this image’s '
                            'capture year or the configured fallback'
                        )
                    else:
                        explanation += ' to: ' + value

                if target:
                    if target == source:
                        explanation += (
                            '. The reviewed target is the '
                            'original image.'
                        )
                    else:
                        explanation += (
                            '. A new copy will be created at '
                            + str(target) +
                            '. The original stays unchanged.'
                        )
                else:
                    explanation += '.'

            else:
                explanation = ''

            self.rights_issue.setText(explanation)
            self.rights_issue.setVisible(bool(explanation))

        def prepare_progressive_table(self, operation='convert'):
            if operation not in ('convert', 'webexport', 'strip'):
                raise ValueError('Unsupported progressive review operation')

            self.table.setColumnCount(5)
            self.table.setHorizontalHeaderLabels((
                'Original',
                'Planned',
                'Metadata found' if operation == 'strip' else 'Destination',
                'Action',
                'Status',
            ))

            if self._review_column_operation != operation:
                settings_name = {
                    'webexport': 'WebExportReview',
                    'convert': 'ConvertReview',
                    'strip': 'StripReviewV3',
                }[operation]

                defaults = (
                    [280, 240, 190, 170, 88]
                    if operation == 'strip'
                    else [300, 230, 200, 120, 88]
                )

                configure_review_columns(
                    self.table, settings_name, defaults,
                    adaptive=True
                )

                self._review_column_operation = operation

            self.table.setColumnHidden(
                2, operation != 'strip'
            )
            self.table.verticalHeader().hide()

            header = self.table.horizontalHeader()

            header.setSectionResizeMode(
                0, QHeaderView.Stretch
            )
            header.setSectionResizeMode(
                1, QHeaderView.Stretch
            )
            header.setSectionResizeMode(
                3, QHeaderView.ResizeToContents
            )
            header.setSectionResizeMode(
                4, QHeaderView.ResizeToContents
            )


        def begin_progressive_inspection(
            self, files, config, policy, operation='convert'
        ):
            self.cancel_thumbnails()
            self.table_controls.begin_population()

            self._progressive_items = []
            self._progressive_context = {
                'operation': operation,
                'config': dict(config),
            }

            entries = [
                {
                    'source': str(path),
                    'status': 'pending',
                    'warnings': [],
                    'rows': [],
                }
                for path in files
            ]

            # This is presentation-only state. The dialog's
            # authoritative approval plan remains unset.
            self.plan = {
                'operation': operation,
                'policy': policy,
                'total': len(files),
                'config': dict(config),
                'entries': entries,
            }

            self._conversion_rows = entries
            self.impact_details.setVisible(
                self.impact_details_button.isChecked()
            )

            control = self.table_controls.status

            if control.findData('pending') < 0:
                control.addItem('Pending', 'pending')

            self.table.setUpdatesEnabled(False)

            try:
                self.table.clearContents()
                self.prepare_progressive_table(operation)
                self.table.setRowCount(len(files))

                for index, path in enumerate(files):
                    items = []

                    for column, value in enumerate((
                        Path(path).name,
                        '',
                        '',
                        '',
                        'Pending',
                    )):
                        item = QTableWidgetItem(value)
                        item.setData(REVIEW_ENTRY_ROLE, index)
                        item.setData(REVIEW_STATUS_ROLE, 'pending')
                        item.setToolTip(str(path))

                        self.table.setItem(index, column, item)
                        items.append(item)

                    self.table.setRowHeight(index, 76)
                    self._progressive_items.append(tuple(items))

                    source_path = str(path)
                    items[0].setData(self._thumbnail_source_role, source_path)
                    self._thumbnail_scheduler.bind_item(source_path, items[0])
            finally:
                self.table.setUpdatesEnabled(True)

            self.table_controls.finish_population()

            if self.table.rowCount() and self.table.currentRow() < 0:
                self.table.selectRow(0)

            self.summary.setText(
                f'Inspecting images: 0 of {len(files):,} (0%)'
            )

            self.show_conversion_impacts()
            self.resume_thumbnails()

        def resume_progressive_review(
            self, files, config, operation,
        ):
            """Reuse existing rows and thumbnails for a new destination."""
            if self.plan is None:
                return False

            entries = self.plan.get('entries', [])

            if (
                len(entries) != len(files)
                or self.table.rowCount() != len(files)
                or self.plan.get('operation') != operation
                or any(
                    entry['source'] != str(path)
                    for entry, path in zip(entries, files)
                )
            ):
                return False

            items = [None] * len(files)

            for row in range(self.table.rowCount()):
                original = self.table.item(row, 0)

                if original is None:
                    return False

                index = original.data(REVIEW_ENTRY_ROLE)

                if (
                    type(index) is not int
                    or not 0 <= index < len(files)
                    or items[index] is not None
                ):
                    return False

                columns = tuple(
                    self.table.item(row, column)
                    for column in range(5)
                )

                if any(item is None for item in columns):
                    return False

                items[index] = columns

            if any(item is None for item in items):
                return False

            self._progressive_items = items
            self._progressive_context = {
                'operation': operation,
                'config': dict(config),
            }

            self.show_conversion_impacts()

            self.summary.setText(
                'Updating destination and output filenames…'
            )

            return True

        def progressive_entry_values(self, entry):
            """Map an inspected record to the shared review columns."""
            status = entry['status']
            context = self._progressive_context
            operation = context['operation']
            config = context['config']

            if operation == 'strip':
                return tuple(
                    format_plan_row(entry, config['mode'])
                )

            if status == 'change':
                planned = Path(entry['target']).name
                destination = str(Path(entry['target']).parent)
            elif status == 'skip':
                planned = '(no output)'
                destination = 'No output'
            else:
                planned = '(no output)'
                destination = 'No output'

            action = ''

            if status != 'error':
                if operation == 'convert':
                    action = conversion_action_text(
                        entry.get('input_format'),
                        config['format'],
                        config if status == 'change' else None,
                    )
                elif operation == 'webexport':
                    action = entry.get('action_text', '')

            return (
                Path(entry['source']).name,
                planned,
                destination,
                action,
                {
                    'change': 'Ready',
                    'skip': 'Skipped',
                    'error': 'Blocked',
                }[status],
            )

        def update_progressive_entries(self, updates):
            if self._progressive_items is None:
                return

            # Stable item references remain valid while sorting
            # changes their displayed row positions. Avoid toggling
            # sort/filter state on every batch when unsorted & unfiltered.
            needs_reconcile = (
                self.table_controls.sort_column >= 0
                or self.table_controls._has_hidden_rows
                or bool(self.table_controls.status.currentData())
            )
            if needs_reconcile:
                self.table_controls.begin_population()
            self.table.setUpdatesEnabled(False)

            try:
                from PySide6.QtGui import QBrush
                default_brush = QBrush()

                for index, entry in updates:
                    if not 0 <= index < len(self._progressive_items):
                        raise ValueError('Invalid inspection record index')

                    previous = self.plan['entries'][index]

                    if previous == entry:
                        continue

                    self.plan['entries'][index] = entry

                    items = self._progressive_items[index]
                    status = entry['status']

                    tooltip = '\n'.join(filter(None, [
                        entry['source'],
                        entry.get('error', ''),
                        entry.get('skip_reason', ''),
                        *entry.get('warnings', []),
                    ]))

                    for item, value in zip(
                        items, self.progressive_entry_values(entry)
                    ):
                        if item.text() != value:
                            item.setText(value)
                        if item.toolTip() != tooltip:
                            item.setToolTip(tooltip)
                        if item.data(REVIEW_STATUS_ROLE) != status:
                            item.setData(REVIEW_STATUS_ROLE, status)

                    for item in items:
                        item.setForeground(default_brush)
                        item.setBackground(default_brush)

            finally:
                self.table.setUpdatesEnabled(True)
                if needs_reconcile:
                    self.table_controls.finish_population()

            self.show_conversion_impacts()
            self.resume_thumbnails()

        def finish_progressive_inspection(self, plan):
            entries = plan['entries']

            if len(entries) != len(self._progressive_items):
                raise ValueError(
                    'Inspection inventory changed; review again.'
                )

            # Final cross-image validation may change provisional
            # statuses. Reconcile from the authoritative plan.
            self.update_progressive_entries(enumerate(entries))

            self.plan = plan
            self._conversion_rows = entries
            self._progressive_items = None
            self._progressive_context = None

            control = self.table_controls.status
            pending = control.findData('pending')

            if pending >= 0:
                if control.currentData() == 'pending':
                    control.setCurrentIndex(control.findData(''))

                control.removeItem(pending)

            self.table_controls.apply_filter()
            self.show_conversion_impacts()
            self.resume_thumbnails()

        def show_plan(self, plan):
            self.recipe_summary.set_recipe(
                plan.get('recipe')
                or plan.get('config', {}).get('recipe')
            )

            progressive = plan['operation'] in (
                'convert', 'webexport', 'strip'
            )

            if progressive:
                if (
                    self._progressive_items is None
                    or len(self._progressive_items) != len(plan['entries'])
                ):
                    self.begin_progressive_inspection(
                        [entry['source'] for entry in plan['entries']],
                        plan.get('config', {}),
                        plan['policy'],
                        plan['operation'],
                    )
                self.finish_progressive_inspection(plan)
            else:
                self.plan = plan
                self.cancel_thumbnails()
                self.table_controls.begin_population()
                self.table.clearContents()

            operation = plan['operation']
            entries = plan['entries']

            self.rights_issue.clear()
            self.rights_issue.hide()

            self._conversion_rows = (
                entries if plan['operation'] in ('convert', 'webexport')
                else []
            )
            self.impact_details.setVisible(
                plan['operation'] in ('convert', 'webexport')
                and self.impact_details_button.isChecked()
            )

            ready = sum(
                e['status'] == 'change' for e in entries
            )
            skipped = sum(
                e['status'] == 'skip' for e in entries
            )
            blocked = sum(
                e['status'] == 'error' for e in entries
            )
            warnings = sum(
                bool(e['warnings']) for e in entries
            )

            labels = {
                'rename': 'Rename Images',
                'convert': 'Convert Format',
                'webexport': 'Web Export',
                'copyright': 'Set creator/copyright/usage',
                'strip': 'Remove Metadata',
                'date': 'Image Capture Dates',
                'location': 'Image Location Tools',
            }

            name = labels[operation]

            if operation == 'location':
                from kim_location import TITLES
                name = TITLES[plan['config']['kind']]

            elif operation == 'date':
                name = {
                    'set': 'Set Image Capture Date',
                    'shift': 'Adjust Image Capture Date',
                    'exif-to-file': 'Set File Date from Image Capture Date',
                    'file-to-exif': 'Set Image Capture Date',
                    'set-file': 'Set File Modification Date',
                    'reference-to-exif': 'Set Image Capture Date',
                    'reference-to-file': 'Set File Modification Date',
                }[plan['config']['kind']]

            elif operation == 'convert':
                fmt = plan['config']['format'].lower()
                display_format = {
                    'webp': 'WebP',
                    'heic': 'HEIC',
                    'heif': 'HEIF',
                    'avif': 'AVIF',
                    'jpeg': 'JPEG',
                    'jpg': 'JPEG',
                    'tif': 'TIFF',
                    'tiff': 'TIFF',
                    'jp2': 'JPEG 2000',
                    'jxl': 'JPEG XL',
                }.get(fmt, fmt.upper())
                name = 'Convert to ' + display_format

            elif operation == 'webexport':
                name += ' - ' + plan['config']['format'].upper()

            elif operation == 'strip':
                name += ' - ' + STRIP_MODE_LABELS[plan['config']['mode']]

            if operation == 'strip':
                parts = [f'{ready} Ready']
                if skipped:
                    parts.append(f'{skipped} Skipped')
                if warnings:
                    parts.append(f'{warnings} Warning' + ('s' if warnings != 1 else ''))
                if blocked:
                    parts.append(f'{blocked} Blocked')
                policy_note = (
                    'Originals untouched.'
                    if plan['policy'] == 'create'
                    else 'Selected originals will be replaced.'
                )
                summary = '; '.join(parts) + '. ' + policy_note
            else:
                if plan['policy'] == 'create':
                    policy = (
                        'Create renamed copies'
                        if operation == 'rename'
                        else 'Create new files (originals untouched)'
                    )
                else:
                    policy = (
                        'Rename selected originals'
                        if operation == 'rename'
                        else 'Explicitly approved replacement'
                    )

                counts = [
                    f'Selected: {plan["total"]}',
                    f'Ready: {ready}',
                ]

                for label, count in (
                    ('Skipped', skipped),
                    ('Warnings', warnings),
                    ('Blocked', blocked),
                ):
                    if count:
                        counts.append(f'{label}: {count}')

                summary = (
                    (
                        name
                        if operation in ('convert', 'webexport')
                        and plan['policy'] == 'create'
                        else f'{name}: {policy}'
                    )
                    + '\n'
                    + '   '.join(counts)
                )

                if not ready and not blocked:
                    summary += (
                        '\nNo selected files require this operation.'
                    )

                partial_convert = (
                    operation in ('convert', 'webexport')
                    and plan['policy'] == 'create'
                )

                if partial_convert and (blocked or skipped):
                    summary += '\nOnly ready images will be processed.'

            if operation in ('rename', 'convert'):
                parts = [f'{ready} Ready']

                if skipped:
                    parts.append(f'{skipped} Skipped')

                if warnings:
                    parts.append(
                        f'{warnings} Warning'
                        + ('s' if warnings != 1 else '')
                    )

                if blocked:
                    parts.append(f'{blocked} Blocked')

                policy_note = (
                    'Originals untouched.'
                    if plan['policy'] == 'create'
                    else 'Selected originals will be changed.'
                )

                summary = '; '.join(parts) + '. ' + policy_note

                if operation == 'convert':
                    summary = name + chr(10) + summary

                if operation == 'convert' and (blocked or skipped):
                    summary += chr(10) + 'Only ready images will be processed.'

                self.summary.setMinimumHeight(0)
                self.summary.setMaximumHeight(16777215)
                self.summary.setSizePolicy(
                    QSizePolicy.Preferred,
                    QSizePolicy.Maximum,
                )
                self.summary.setAlignment(Qt.AlignLeft | Qt.AlignTop)

            self.summary.setText(summary)

            if progressive:
                self.show_conversion_impacts()
                return

            if operation == 'rename':
                headings = (
                    'Current',
                    'Proposed',
                    'Destination',
                    'Status',
                )

            elif operation == 'convert':
                headings = (
                    'Original',
                    'Planned',
                    'Destination',
                    'Action',
                    'Status',
                )

            elif operation == 'strip':
                headings = (
                    'Original',
                    'Planned',
                    'Metadata found',
                    'Action',
                    'Status',
                )

            elif operation == 'copyright':
                headings = (
                    'Filename',
                    'Field',
                    'Current',
                    'Proposed',
                    'Status',
                )

            else:
                headings = (
                    'Current filename',
                    'Field or category',
                    'Current value',
                    'Proposed change',
                    'Status' if operation == 'date' else 'Status / warnings',
                )

            self.table.setColumnCount(len(headings))
            self.table.setHorizontalHeaderLabels(headings)

            self.table.setColumnHidden(
                2, operation in ('convert', 'webexport')
            )


            self.table.setRowCount(
                len(entries)
                if operation == 'strip'
                else sum(
                    max(
                        1,
                        sum(
                            bool(plan['config'].get(key))
                            for key in ('creator', 'notice', 'rights')
                        ),
                    )
                    if operation == 'copyright'
                    and entry['status'] == 'error'
                    else len(entry['rows'])
                    for entry in entries
                )
            )

            header = self.table.horizontalHeader()
            header.setStretchLastSection(False)
            header.setMinimumSectionSize(72)
            header.setResizeContentsPrecision(40)

            # Give filenames the remaining space while allowing
            # users to resize the substantive review columns.
            for column in range(len(headings)):
                header.setSectionResizeMode(
                    column, QHeaderView.Interactive
                )

            header.setSectionResizeMode(
                0, QHeaderView.Stretch
            )

            if operation == 'rename':
                self.table.setColumnWidth(1, 190)
                self.table.setColumnWidth(2, 175)
            elif operation == 'convert':
                self.table.setColumnWidth(1, 230)
                self.table.setColumnWidth(2, 200)
                self.table.setColumnWidth(3, 95)
            elif operation == 'strip':
                self.table.setColumnWidth(1, 240)
                self.table.setColumnWidth(2, 190)
                self.table.setColumnWidth(3, 170)
            elif operation == 'copyright':
                self.table.setColumnWidth(0, 245)
                self.table.setColumnWidth(1, 280)
                self.table.setColumnWidth(2, 100)
                self.table.setColumnWidth(3, 100)
                self.table.setColumnWidth(4, 75)
                for column in range(5):
                    header.setSectionResizeMode(
                        column, QHeaderView.Interactive
                    )
                header.setStretchLastSection(False)
            else:
                self.table.setColumnWidth(1, 150)
                self.table.setColumnWidth(2, 190)
                self.table.setColumnWidth(3, 230)

            if operation != 'copyright':
                header.setSectionResizeMode(
                    len(headings) - 1,
                    QHeaderView.ResizeToContents
                )

            ordinary_column_names = {
                'rename': 'RenameReviewV2',
                'date': 'DateReviewV2',
                'strip': 'StripReviewV3',
            }

            ordinary_column_name = ordinary_column_names.get(
                operation
            )

            if ordinary_column_name:
                from kim_review_ui import (
                    configure_image_review_table,
                )

                default_widths = [
                    280 if column == 0
                    else max(90, self.table.columnWidth(column))
                    for column in range(len(headings))
                ]

                configure_image_review_table(
                    self.table,
                    ordinary_column_name,
                    default_widths,
                    compact_columns=(len(headings) - 1,),
                )

            row = 0

            for entry_index, entry in enumerate(entries):
                status = entry['status']

                status_label = {
                    'change': 'Ready',
                    'skip': 'Skipped',
                    'error': 'Blocked',
                }[status]

                if operation == 'copyright':
                    tooltip = '\n'.join(filter(None, [
                        entry['source'],
                        entry.get('error', ''),
                        entry.get('skip_reason', ''),
                        *entry['warnings'],
                    ]))
                else:
                    tooltip = '\n'.join(filter(None, [
                        entry['source'],
                        entry.get('error', ''),
                        entry.get('skip_reason', ''),
                        *entry['warnings'],
                        *(
                            ' | '.join(
                                str(value)
                                for value in values
                            )
                            for values in entry['rows']
                        ),
                    ]))

                if operation in ('strip', 'copyright') and entry['status'] == 'change':
                    tooltip += '\nOutput file: ' + entry['target']

                if operation == 'strip':
                    rows = [
                        format_plan_row(
                            entry,
                            plan['config']['mode'],
                        )
                    ]

                elif operation == 'rename':
                    rows = [
                        [
                            values[0],
                            values[1],
                            values[2],
                            status_label,
                        ]
                        for values in entry['rows']
                    ]

                elif operation == 'convert':
                    # Simplify display text, not the approved plan.
                    # Full diagnostics remain available in the tooltip
                    # and selected-image details.
                    output_format = plan['config']['format'].upper()
                    input_format = str(
                        entry.get('input_format') or 'Image'
                    ).upper()
                    action_text = (
                        f'{input_format} - {output_format}'
                    )
                    if status == 'change':
                        action_text += conversion_encoder_suffix(plan['config'])
                    rows = [
                        [
                            values[0],
                            values[1],
                            'No output' if status == 'skip'
                            else values[2],
                            action_text if status != 'error'
                            else values[3],
                            status_label,
                        ]
                        for values in entry['rows']
                    ]

                elif operation == 'copyright':
                    rows = []

                    if status == 'error':
                        requested = [
                            ('creator', 'Creator'),
                            ('notice', 'Copyright'),
                            ('rights', 'Usage terms'),
                        ]

                        for key, field_name in requested:
                            if plan['config'].get(key):
                                rows.append([
                                    Path(entry['source']).name,
                                    field_name,
                                    '',
                                    '',
                                    'Blocked',
                                ])

                        if not rows:
                            rows.append([
                                Path(entry['source']).name,
                                'Rights metadata',
                                '',
                                '',
                                'Blocked',
                            ])
                    else:
                        for values in entry['rows']:
                            original_field = str(values[1])

                            field_name = original_field.split(
                                ' (', 1
                            )[0]

                            tag = (
                                original_field.split(' (', 1)[1]
                                .rstrip(')')
                                if ' (' in original_field
                                else ''
                            )

                            current = (
                                'Absent'
                                if values[2] == '(absent)'
                                else 'Present'
                            )

                            planned_state = str(values[4])

                            if planned_state in (
                                'Already correct',
                                'Preserve unchanged',
                            ):
                                planned = 'Unchanged'
                            elif planned_state == 'Set / replace':
                                planned = (
                                    'Set'
                                    if current == 'Absent'
                                    else 'Replace'
                                )
                            else:
                                raise ValueError(
                                    'Unexpected rights plan state: '
                                    + planned_state
                                )

                            if tag:
                                field_name += ' (' + tag + ')'

                            rows.append([
                                str(values[0]),
                                field_name,
                                current,
                                planned,
                                status_label,
                            ])
                else:
                    rows = [
                        list(values)
                        for values in entry['rows']
                    ]

                for values in rows:
                    if (
                        operation not in (
                            'rename', 'convert', 'strip',
                            'copyright'
                        )
                        and entry['warnings']
                    ):
                        values[-1] += (
                            '\n' + '\n'.join(entry['warnings'])
                        )

                    for column, value in enumerate(values):
                        item = QTableWidgetItem(str(value))
                        item.setToolTip(str(value) + chr(10) + tooltip)
                        item.setData(REVIEW_ENTRY_ROLE, entry_index)
                        item.setData(REVIEW_STATUS_ROLE, status)

                        if operation == 'copyright':
                            item.setData(
                                Qt.UserRole + 2,
                                entry['source'],
                            )

                        if operation == 'copyright':
                            item.setData(
                                Qt.UserRole,
                                entry.get('error', '')
                                if status == 'error'
                                else '',
                            )

                        self.table.setItem(
                            row, column, item
                        )

                    self.table.setRowHeight(
                        row,
                        76 if operation in (
                            'strip', 'convert'
                        ) else 30,
                    )

                    review_row_style(
                        self.table,
                        row,
                        status == 'skip' and operation != 'strip',
                    )

                    if operation in ('strip', 'convert'):
                        source_item = self.table.item(row, 0)
                        if source_item is not None:
                            source_item.setData(
                                self._thumbnail_source_role,
                                entry['source'],
                            )
                            self._thumbnail_scheduler.bind_item(
                                entry['source'], source_item
                            )

                    if operation == 'convert':
                        self._conversion_rows.append(entry)

                    row += 1

            fit_review_table(self.table)

            if operation == 'copyright' and self.table.rowCount():
                first_blocked = next(
                    (
                        index
                        for index in range(self.table.rowCount())
                        if self.table.item(index, 4)
                        and self.table.item(index, 4).text()
                        == 'Blocked'
                    ),
                    0,
                )
                self.table.selectRow(first_blocked)
                self.show_rights_issue()

            if operation == 'convert' and self._conversion_rows:
                self.table.selectRow(0)
                self.show_conversion_impacts()

            self.table_controls.finish_population()

            if operation == 'strip':
                distinct_statuses = {e['status'] for e in entries}
                multiple_statuses = len(distinct_statuses) > 1

                if not multiple_statuses:
                    self.table_controls.status.setCurrentIndex(0)

                self.table_controls.setVisible(True)
                self.table_controls.status.setEnabled(multiple_statuses)

                self.impact_details_button.setChecked(False)
                self.impact_details_button.setText('Show details')
                self.show_strip_details()

                self.table.setMinimumHeight(150)
                self.table.setMaximumHeight(16777215)
                self.table.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Expanding,
                )

                self.layout().setSpacing(6)

                header = self.table.horizontalHeader()
                header.setSectionResizeMode(QHeaderView.Interactive)

                if self.table.columnCount() == 5:
                    available = max(
                        600,
                        self.table.viewport().width(),
                    )

                    for column, fraction in enumerate(
                        (0.32, 0.30, 0.19, 0.12, 0.07)
                    ):
                        header.resizeSection(
                            column,
                            max(64, int(available * fraction)),
                        )

            if operation in ('strip', 'convert'):
                self.resume_thumbnails()



    class RightsReviewTree(QWidget):
        """Group reviewed rights assignments without modifying the plan."""

        def __init__(self, parent=None):
            super().__init__(parent)

            from PySide6.QtWidgets import (
                QTreeWidget, QTreeWidgetItem,
            )

            self.item_type = QTreeWidgetItem
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(4)

            controls = QHBoxLayout()
            controls.addWidget(QLabel('Show:'))

            self.filter = QComboBox()

            for label, state in (
                ('All images', ''),
                ('Ready images', 'change'),
                ('Unchanged images', 'skip'),
                ('Blocked images', 'error'),
            ):
                self.filter.addItem(label, state)

            controls.addWidget(self.filter, 1)
            layout.addLayout(controls)

            self.tree = QTreeWidget(self)
            self.tree.setColumnCount(4)
            self.tree.setHeaderLabels([
                'Image / field',
                'Current',
                'Proposed',
                'Status',
            ])

            self.tree.setRootIsDecorated(True)
            self.tree.setAlternatingRowColors(True)
            self.tree.setUniformRowHeights(True)
            self.tree.setWordWrap(False)
            self.tree.setMinimumHeight(180)

            self.tree.setHorizontalScrollMode(
                QAbstractItemView.ScrollPerPixel
            )
            self.tree.setVerticalScrollMode(
                QAbstractItemView.ScrollPerPixel
            )
            self.tree.setSizePolicy(
                QSizePolicy.Expanding,
                QSizePolicy.Expanding,
            )

            header = self.tree.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(
                QHeaderView.Interactive
            )

            self.tree.setColumnWidth(0, 300)
            self.tree.setColumnWidth(1, 220)
            self.tree.setColumnWidth(2, 330)
            self.tree.setColumnWidth(3, 110)

            header.setSectionResizeMode(
                2, QHeaderView.Stretch
            )

            layout.addWidget(self.tree, 1)

            self.filter.currentIndexChanged.connect(
                self.apply_filter
            )

        def clear(self):
            self.tree.clear()

        def add_item(self, parent, values):
            item = self.item_type(
                [str(value) for value in values]
            )

            if parent is None:
                self.tree.addTopLevelItem(item)
            else:
                parent.addChild(item)

            for column, value in enumerate(values):
                item.setToolTip(column, str(value))

            return item

        def apply_filter(self, *_):
            state = self.filter.currentData()

            for index in range(
                self.tree.topLevelItemCount()
            ):
                item = self.tree.topLevelItem(index)
                item.setHidden(
                    bool(state)
                    and item.data(0, Qt.UserRole) != state
                )

        @staticmethod
        def summarize(values):
            distinct = list(dict.fromkeys(values))

            if not distinct:
                return ''

            if len(distinct) == 1:
                return distinct[0]

            return 'Mixed values'

        def show_plan(self, plan):
            self.tree.setUpdatesEnabled(False)

            try:
                self.clear()

                entries = plan['entries']

                for entry in entries:
                    source = entry['source']
                    target = entry.get('target')
                    state = entry['status']

                    status = {
                        'change': 'Ready',
                        'skip': 'Unchanged',
                        'error': 'Blocked',
                    }.get(state, state)

                    image = self.add_item(None, (
                        Path(source).name,
                        '',
                        '',
                        status,
                    ))

                    image.setData(0, Qt.UserRole, state)
                    image.setToolTip(0, source)

                    font = image.font(0)
                    font.setBold(True)
                    image.setFont(0, font)

                    if target:
                        output = self.add_item(image, (
                            'Output',
                            '',
                            Path(target).name,
                            '',
                        ))
                        output.setToolTip(2, target)

                    groups = {}

                    for row in entry.get('rows', ()):
                        if len(row) != 5:
                            raise ValueError(
                                'Unexpected rights review row.'
                            )

                        _, label, current, proposed, action = row

                        field, separator, representation = (
                            label.rpartition(' (')
                        )

                        if (
                            not separator
                            or not representation.endswith(')')
                        ):
                            field = label
                            representation = label
                        else:
                            representation = representation[:-1]

                        field = {
                            'Creator / Artist': 'Creator',
                            'Copyright Notice': 'Copyright',
                            'Usage Rights': 'Usage terms',
                        }.get(field, field)

                        groups.setdefault(field, []).append((
                            representation,
                            current,
                            proposed,
                            action,
                        ))

                    for field, representations in groups.items():
                        current = self.summarize([
                            value[1]
                            for value in representations
                        ])

                        proposed = self.summarize([
                            value[2]
                            for value in representations
                        ])

                        action = (
                            'Set / replace'
                            if any(
                                value[3] == 'Set / replace'
                                for value in representations
                            )
                            else 'Unchanged'
                        )

                        group = self.add_item(image, (
                            f'{field} ({len(representations)})',
                            current,
                            proposed,
                            action,
                        ))

                        for representation in representations:
                            self.add_item(
                                group, representation
                            )

                    if entry.get('error'):
                        error = entry['error']

                        self.add_item(image, (
                            'Blocked reason',
                            '',
                            error,
                            'Blocked',
                        ))

                        image.setToolTip(3, error)

                    for warning in entry.get('warnings', ()):
                        self.add_item(image, (
                            'Warning',
                            '',
                            warning,
                            '',
                        ))

                    image.setExpanded(
                        len(entries) == 1
                        or state == 'error'
                    )

                self.apply_filter()

            finally:
                self.tree.setUpdatesEnabled(True)


    class PlanWorker(QThread):
        progress=Signal(int,int,str)
        entries_ready=Signal(object)
        def __init__(self,operation,policy,files,config,seeds,parent,conversion_cache=None):
            super().__init__(parent)
            self.arguments=(operation,policy,files,config,seeds)
            self.plan=None
            self.error=None
            self.conversion_cache = dict(conversion_cache or {})

        def run(self):
            batch = []
            last_emit = time.monotonic()

            def flush():
                nonlocal last_emit

                if batch and not self.isInterruptionRequested():
                    self.entries_ready.emit(tuple(batch))
                    batch.clear()
                    last_emit = time.monotonic()

            def entry_ready(index, entry):
                batch.append((index, entry))

                if (
                    len(batch) >= 32
                    or time.monotonic() - last_emit >= 0.08
                ):
                    flush()

            progressive = self.arguments[0] in (
                'convert', 'webexport', 'strip'
            )

            try:
                self.plan=build_plan(
                    *self.arguments,
                    progress=(
                        (lambda *_: None)
                        if progressive else self.progress.emit
                    ),
                    cancelled=self.isInterruptionRequested,
                    conversion_cache=self.conversion_cache,
                    entry_ready=entry_ready if progressive else None,
                )

                flush()
            except Exception as exc:
                self.error=str(exc)

    class PreviewDialog(QDialog):
        def __init__(self, spec, parent=None):
            super().__init__(parent)

            self.spec = spec = copy.deepcopy(spec)
            self.source_identities = {}
            self.plan = None
            self.failure = None
            self.worker = None
            self.closing = False
            self.pending = False
            self.destination_lifecycle = None
            self.destination_entry = None
            self.destination_controls = None
            self.back_button = None
            self.metadata_exclusion = None
            self.excluded_entries = []

            if spec['operation'] in ('convert', 'webexport') and spec.get('seeds'):
                self.default_convert_seeds = [
                    str(Path(source).parent / Path(seed).name)
                    for source, seed in zip(
                        spec['files'], spec['seeds']
                    )
                ]
            else:
                self.default_convert_seeds = []

            review_titles = {
                'rename': 'Rename images',
                'convert': 'Convert',
                'webexport': 'Web Export',
                'copyright': 'Set creator/copyright/usage',
                'strip': 'Remove Metadata',
                'date': 'Set dates',
            }

            if spec['operation'] == 'location':
                from kim_location import TITLES
                action_title = TITLES[
                    spec['config']['kind']
                ].rstrip('…')
            else:
                action_title = review_titles[spec['operation']]

            self.setWindowTitle(review_title(action_title))

            layout = QVBoxLayout(self)
            self.mode_select = None

            if spec['operation'] == 'strip':
                controls = QHBoxLayout()
                controls.addWidget(QLabel('Metadata to remove'))

                self.mode_select = QComboBox()

                for mode in ('gps', 'ai', 'all'):
                    self.mode_select.addItem(STRIP_MODE_LABELS[mode], mode)

                selected = self.mode_select.findData(
                    spec['config']['mode']
                )
                self.mode_select.setCurrentIndex(
                    max(0, selected)
                )
                self.mode_select.setEnabled(not spec.get('fixed_strip_mode', False))

                controls.addWidget(
                    self.mode_select, 1
                )
                layout.addLayout(controls)

                current_mode = self.mode_select.currentData() or 'all'
                self.strip_mode_note = QLabel(
                    STRIP_MODE_SHORT_NOTES.get(current_mode, '')
                )
                self.strip_mode_note.setToolTip(
                    STRIP_MODE_EXPLANATIONS.get(current_mode, '')
                )
                self.strip_mode_note.setWordWrap(True)
                layout.addWidget(self.strip_mode_note)

                profile_name = spec.get('config', {}).get('privacy_profile_name', '')
                if profile_name and profile_name != 'Preserve metadata':
                    self.privacy_profile_note = QLabel(
                        f'Initial removal mode proposed by: {profile_name}. '
                        'The selected removal mode determines what is removed.'
                    )
                    self.privacy_profile_note.setWordWrap(True)
                    layout.addWidget(self.privacy_profile_note)

            self.view = PreviewView()
            self.recipe_editor = None

            if spec.get('config', {}).get('recipe'):
                self.view.recipe_summary.enable_recipe_editing(
                    self.edit_review_recipe
                )

            if spec['operation'] in ('convert', 'webexport'):
                table = self.view.table
                details = self.view.impact_details
                inventory_layout = self.view.layout()

                table.verticalHeader().hide()

                table.setMinimumHeight(230)
                table.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Expanding,
                )
                table.setVerticalScrollMode(
                    QAbstractItemView.ScrollPerPixel
                )

                details.setMinimumHeight(85)
                details.setMaximumHeight(145)
                details.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Fixed,
                )

                inventory_layout.setStretchFactor(table, 1)
                inventory_layout.setStretchFactor(details, 0)

                self.view.impact_details_button.show()
                details.hide()

            self.view.recipe_summary.set_recipe(
                spec['config'].get('recipe')
            )

            if spec['operation'] in ('convert', 'webexport'):
                self.view.prepare_progressive_table(
                    spec['operation']
                )

            self.rights_tree = None

            if spec['operation'] == 'copyright':
                self.view.table.hide()
                self.view.table_controls.hide()
                self.view.rights_issue.hide()

                self.rights_tree = RightsReviewTree(self.view)

                self.view.layout().insertWidget(
                    1, self.rights_tree, 1
                )

                self.view.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Expanding,
                )

                layout.addWidget(self.view, 1)

                remember_dialog_size(
                    self,
                    'GroupedRightsReview',
                    QSize(1000, 540),
                )
            elif spec['operation'] in ('convert', 'webexport'):
                layout.addWidget(self.view, 1)
                self.view.summary.setSizePolicy(
                    QSizePolicy.Preferred, QSizePolicy.Fixed
                )
                self.view.summary.setAlignment(
                    Qt.AlignLeft | Qt.AlignTop
                )
                self.view.layout().setStretchFactor(self.view.table, 1)
            else:
                layout.addWidget(self.view)

            # Convert uses inventory-only review. The shared
            # comparison implementation remains available
            # without constructing an unused widget or cache.

            self.destination_status = None

            if (
                spec['operation'] == 'rename'
                or (spec['operation'] in ('convert', 'webexport', 'strip', 'copyright')
                    and spec['policy'] == 'create')
            ):
                seed_parents = {str(Path(seed).parent) for seed in spec['seeds'] or ()}
                initial = ''
                if len(seed_parents) == 1 and any(
                    Path(seed).parent != Path(source).parent
                    for source, seed in zip(spec['files'], spec['seeds'])
                ):
                    initial = next(iter(seed_parents))

                if spec['operation'] in ('webexport', 'rename', 'strip', 'copyright'):
                    initial = spec['config'].get('directory', '')

                self.destination_controls = DestinationControls(
                    initial,
                    str(Path(spec['files'][0]).parent),
                    {
                        'webexport': 'Choose Web Export destination',
                        'rename': 'Choose Rename destination',
                        'convert': 'Choose Convert destination',
                        'strip': 'Choose Remove Metadata destination',
                        'copyright': 'Choose creator and copyright destination',
                    }[spec['operation']],
                    preserve_alias=spec['operation'] in ('convert', 'webexport', 'strip', 'copyright'),
                )
                self.destination_entry = self.destination_controls.entry
                self.destination_status = self.destination_controls.feedback
                layout.addWidget(self.destination_controls)
                from kim_review_ui import (
                    DestinationReviewLifecycle,
                )

                self.destination_lifecycle = (
                    DestinationReviewLifecycle(
                        self.destination_controls,
                        self,
                        invalidate=self.invalidate_convert_destination,
                        replan=self.apply_convert_destination,
                        unchanged=self.restore_convert_destination,
                    )
                )

            if spec.get('allow_metadata_exclusion') or (spec['operation'] == 'rename' and spec['config']['method'] == 'exifdate'):
                from PySide6.QtWidgets import QCheckBox
                self.metadata_exclusion = QCheckBox('Apply changes to ready images and exclude blocked images')
                self.metadata_exclusion.toggled.connect(self.refresh_approval)
                self.metadata_exclusion.hide()
                layout.addWidget(self.metadata_exclusion)

            button_row = QHBoxLayout()
            can_return = spec.get('metadata_settings', False) or (spec['operation'] == 'convert'
                          and spec['config'].get('return_to_settings') == 'true')
            self.apply, self.buttons, self.back_button = review_buttons(
                button_row, self.accept, self.reject,
                back=self.back_to_convert_settings if can_return else None,
            )
            self.apply.setEnabled(False)

            layout.addLayout(button_row)

            if (
                spec['operation'] == 'strip'
                and not spec.get('fixed_strip_mode', False)
            ):
                self.apply.setText('Review Changes…')
                self.setWindowTitle('KIMng - Remove Metadata')

            if self.mode_select is not None:
                self.mode_select.currentIndexChanged.connect(
                    self.mode_changed
                )

            if self.spec['operation'] in ('convert', 'webexport'):
                from kim_review_ui import (
                    remember_image_review_size,
                )

                remember_image_review_size(
                    self,
                    'WebExportReviewAdaptive'
                    if self.spec['operation'] == 'webexport'
                    else 'ConvertReviewAdaptive',
                    self.view.table,
                )
            if self.spec['operation'] in ('convert', 'webexport'):
                column_settings = (
                    'WebExportReview'
                    if self.spec['operation'] == 'webexport'
                    else 'ConvertReview'
                )

                self.finished.connect(
                    lambda _: save_review_columns(
                        self.view.table, column_settings
                    )
                )

            # Other ordinary image reviews use the same
            # geometry and column persistence as Convert.
            ordinary_review_names = {
                'rename': 'RenameReviewV2',
                'date': 'DateReviewV2',
                'strip': 'StripReviewV3',
            }

            ordinary_settings_name = ordinary_review_names.get(
                self.spec['operation']
            )

            if ordinary_settings_name:
                remember_dialog_size(
                    self,
                    ordinary_settings_name,
                    QSize(960, 460),
                )

                self.finished.connect(
                    lambda _: save_review_columns(
                        self.view.table,
                        ordinary_settings_name,
                    )
                )

            self.conversion_cache = {}
            self.initial_plan_pending = True
            self.view.summary.setText(
                'Preparing selected images…'
            )

            if self.destination_entry is not None:
                self.destination_controls.setEnabled(False)


        def paintEvent(self, event):
            super().paintEvent(event)

            if self.initial_plan_pending:
                self.initial_plan_pending = False
                QTimer.singleShot(0, self.start_initial_plan)


        def start_initial_plan(self):
            if self.closing or self.worker or not self.isVisible():
                return

            if self.destination_entry is not None:
                self.destination_controls.setEnabled(True)

            self.start_plan()

        @property
        def destination_dirty(self):
            return self.destination_lifecycle is not None and self.destination_lifecycle.dirty

        def invalidate_convert_destination(self, *_):
            if self.destination_entry is None:
                return

            self.apply.setEnabled(False)

            self.destination_status.setText(
                'Updating destination review…'
            )
        def restore_convert_destination(self):
            if self.plan is None and self.worker is None:
                self.start_plan()
            else:
                self.refresh_approval()

        def apply_convert_destination(self, directory):
            self.destination_controls.set_current(directory)

            if self.spec['operation'] in ('webexport', 'rename', 'strip', 'copyright'):
                self.spec['config']['directory'] = directory

            if self.spec['operation'] in ('convert', 'webexport'):
                self.spec['seeds'] = (
                    [str(Path(directory) / Path(seed).name) for seed in self.default_convert_seeds]
                    if directory else list(self.default_convert_seeds)
                )

            self.plan = None
            self.apply.setEnabled(False)

            if self.worker is not None:
                self.pending = True
                self.worker.requestInterruption()
            else:
                self.start_plan()

        def back_to_convert_settings(self):
            if self.worker is not None:
                return

            self.done(131)

        def requested_outputs(self):
            config = copy.deepcopy(self.spec['config'])
            seeds = self.spec['seeds']

            if self.mode_select is not None:
                mode = self.mode_select.currentData()
                config['mode'] = mode
                seeds = self.spec['strip_seeds'][mode]

            if (
                self.spec['operation'] in ('strip', 'copyright')
                and self.spec['policy'] == 'create' and config.get('directory')
            ):
                seeds = [str(Path(config['directory']) / Path(seed).name) for seed in seeds]

            return config, seeds

        def start_plan(self):

            self.plan = None
            self.failure = None
            self.apply.setEnabled(False)

            if self.rights_tree is not None:
                self.rights_tree.clear()

            config, seeds = self.requested_outputs()

            if self.spec['operation'] in ('convert', 'webexport', 'strip'):
                reuse_review_table = (
                    bool(self.conversion_cache)
                    and self.view.resume_progressive_review(
                        self.spec['files'],
                        config,
                        self.spec['operation'],
                    )
                )

                if not reuse_review_table:
                    self.view.begin_progressive_inspection(
                        self.spec['files'],
                        config,
                        self.spec['policy'],
                        self.spec['operation'],
                    )

            self.worker = PlanWorker(
                self.spec['operation'],
                self.spec['policy'],
                self.spec['files'],
                config,
                seeds,
                self,
                conversion_cache=self.conversion_cache,
            )

            stage = (
                'Checking planned destination for'
                if self.spec['operation'] == 'convert'
                and self.conversion_cache
                else 'Inspecting'
            )

            self.worker.progress.connect(
                lambda i, n, path:
                self.view.summary.setText(
                    f'{stage} image {i+1} of {n}: '
                    f'{Path(path).name}'
                )
            )

            self.worker.entries_ready.connect(
                self.receive_inspection_entries
            )

            self.worker.finished.connect(
                self.plan_finished
            )
            self.worker.start()

        def receive_inspection_entries(self, updates):
            if (
                self.sender() is not self.worker
                or self.closing
                or self.pending
                or self.destination_dirty
            ):
                return

            self.view.update_progressive_entries(updates)

            completed = updates[-1][0] + 1
            total = len(self.spec['files'])
            percent = int(completed * 100 / max(1, total))

            if self.spec['operation'] == 'webexport':
                cached_count = len(self.conversion_cache)

                if cached_count >= total:
                    stage = 'Checking destination'
                elif cached_count:
                    stage = (
                        'Updating destination and inspecting '
                        'remaining images'
                    )
                else:
                    stage = 'Inspecting images'
            else:
                stage = (
                    'Checking destination'
                    if self.conversion_cache
                    else 'Inspecting images'
                )

            self.view.summary.setText(
                f'{stage}: {completed:,} of {total:,} '
                f'({percent}%)'
            )

        def mode_changed(self, *_):
            self.apply.setEnabled(False)
            self.plan = None

            if hasattr(self, 'strip_mode_note') and self.mode_select is not None:
                mode = self.mode_select.currentData() or 'all'
                self.strip_mode_note.setText(
                    STRIP_MODE_SHORT_NOTES.get(mode, '')
                )
                self.strip_mode_note.setToolTip(
                    STRIP_MODE_EXPLANATIONS.get(mode, '')
                )

            self.view.cancel_thumbnails()
            self.view.table_controls.begin_population()
            self.view.table.setRowCount(0)
            self.view.summary.setText(
                'Inspecting selected images…'
            )

            if self.worker:
                self.pending = True
                self.worker.requestInterruption()
            else:
                self.start_plan()

        def plan_finished(self):
            worker, self.worker = self.worker, None

            try:
                if self.spec['operation'] in ('strip', 'copyright'):
                    # Keep only the latest completed observation per selected source.
                    latest = {key[0]: (key, observed) for key, observed in worker.conversion_cache.items()}
                    self.conversion_cache = dict(latest.values())
                if (
                    self.spec['operation'] == 'webexport'
                    and not self.closing
                ):
                    selected = {
                        os.path.abspath(path)
                        for path in self.spec['files']
                    }

                    self.conversion_cache = {
                        key: value
                        for key, value
                        in worker.conversion_cache.items()
                        if (
                            len(key) == 2
                            and key[0] == 'recipe-review'
                            and key[1] in selected
                        )
                    }

                if self.closing:
                    super().reject()

                elif self.pending:
                    if self.spec['operation'] == 'convert':
                        self.conversion_cache = dict(
                            worker.conversion_cache
                        )

                    self.pending = False
                    self.start_plan()

                elif self.destination_dirty:
                    return

                elif worker.error:
                    self.show_failure(worker.error)

                else:
                    self.plan = worker.plan

                    for entry in self.plan['entries']:
                        stamp = entry.get('identity')
                        if stamp and self.source_identities.setdefault(entry['source'], tuple(stamp)) != tuple(stamp):
                            raise ValueError('Source changed while the review was open: ' + entry['source'])

                    if self.plan['operation'] == 'convert':
                        # Retain only observations belonging to the
                        # currently qualified selection. Do not grow
                        # the cache across obsolete source identities.
                        identities = {
                            (
                                entry['source'],
                                tuple(entry['identity']),
                            )
                            for entry in self.plan['entries']
                            if entry.get('identity')
                        }

                        self.conversion_cache = {
                            source: cached
                            for source, cached in worker.conversion_cache.items()
                            if (source, cached.identity) in identities
                        }

                    if self.rights_tree is not None:
                        self.rights_tree.show_plan(self.plan)

                        entries = self.plan['entries']

                        ready = sum(
                            entry['status'] == 'change'
                            for entry in entries
                        )
                        skipped = sum(
                            entry['status'] == 'skip'
                            for entry in entries
                        )
                        blocked = sum(
                            entry['status'] == 'error'
                            for entry in entries
                        )

                        self.view.summary.setText(
                            'Review creator, copyright and usage changes.\n'
                            f'{len(entries)} images · '
                            f'{ready} ready · '
                            f'{skipped} unchanged · '
                            f'{blocked} blocked'
                        )
                    else:
                        self.view.show_plan(self.plan)

                    errors = [
                        entry['error']
                        for entry in self.plan['entries']
                        if entry['status'] == 'error'
                    ]

                    if self.metadata_exclusion is not None:
                        self.metadata_exclusion.setChecked(False)
                        self.metadata_exclusion.setVisible(bool(errors) and all(
                            self.excludable(entry) for entry in self.plan['entries'] if entry['status'] == 'error'
                        ))
                    self.refresh_approval()

                    if errors:
                        # Per-image blocking reasons belong to the
                        # completed review, not workflow failure state.
                        print(
                            'Preview Changes: '
                            + '\\n'.join(dict.fromkeys(errors)),
                            file=sys.stderr,
                        )

                    width = 880 if self.mode_select else 1050
                    extra = 178 if self.mode_select else 125

                    if self.spec['operation'] not in (
                        'copyright', 'convert',
                        'webexport', 'strip'
                    ):
                        self.resize(
                            width,
                            min(
                                785,
                                max(
                                    245,
                                    self.view.table.height() + extra,
                                ),
                            ),
                        )
                    if self.spec['operation'] in (
                        'convert', 'webexport'
                    ):
                        self.view.table.setMaximumHeight(16777215)
                        self.view.table.setSizePolicy(
                            QSizePolicy.Expanding, QSizePolicy.Expanding
                        )
                        self.view.layout().setStretchFactor(self.view.table, 1)

                        header = self.view.table.horizontalHeaderItem(3)
                        if header is not None and header.text() == 'Action':
                            for row in range(self.view.table.rowCount()):
                                action = self.view.table.item(row, 3)
                                if action is not None:
                                    action.setText(
                                        action.text().replace(' - ', ' → ')
                                    )

                        clamp_review_geometry(self)

            except Exception as exc:
                self.show_failure(str(exc))

            finally:
                worker.deleteLater()



        def show_failure(self, message):
            self.plan = None
            self.failure = message
            self.apply.setEnabled(False)

            self.view.summary.setText(
                'Preview Changes could not be planned. '
                'No images were changed.\n'
                + message
                + '\nCancel and review a fresh plan.'
            )

            print(
                'Preview Changes: ' + message,
                file=sys.stderr,
            )

        def excludable(self, entry):
            return exclusion_eligible(self.spec['operation'], self.spec['config'], entry)

        def approved_review(self):
            if (not self.plan or self.worker or self.pending or self.closing or self.destination_dirty
                    or self.recipe_editor is not None):
                raise ValueError('Review is incomplete.')
            op, policy = self.spec['operation'], self.spec['policy']
            config, seeds = self.requested_outputs()
            sources = self.spec['files']
            if op in ('convert', 'webexport') and policy == 'create':
                reviewed_inventory(self.plan, op, policy, dict(config, policy=policy), sources)
                return convert_approval_plan(self.plan) if op == 'convert' else approve_recipe_review(dict(self.plan))
            blocked = [entry for entry in self.plan['entries'] if entry['status'] == 'error']
            excluded = ()
            if self.metadata_exclusion is not None and self.metadata_exclusion.isChecked():
                if not all(self.excludable(entry) for entry in blocked):
                    raise ValueError('A blocked image requires a fresh review.')
                excluded = [entry['source'] for entry in blocked]
            return approve_reviewed_subset(self.plan, op, policy, config, sources, excluded, seeds=seeds)

        def review_readiness(self):
            if (
                not self.plan
                or self.worker
                or self.pending
                or self.closing
                or self.destination_dirty
                or self.recipe_editor is not None
            ):
                raise ValueError('Review is incomplete.')

            operation = self.spec['operation']
            policy = self.spec['policy']
            config, _seeds = self.requested_outputs()

            blocked = reviewed_inventory(
                self.plan,
                operation,
                policy,
                dict(config, policy=policy),
                self.spec['files'],
            )

            if operation in ('convert', 'webexport') and policy == 'create':
                expected_rows = len(self.plan['entries'])
                if (
                    self.view.plan is not self.plan
                    or self.view.table.rowCount() != expected_rows
                    or len(self.view._conversion_rows) != expected_rows
                ):
                    raise ValueError('Review inventory is incomplete.')
                return

            if blocked and (
                self.metadata_exclusion is None
                or not self.metadata_exclusion.isChecked()
                or not all(self.excludable(entry) for entry in blocked)
            ):
                raise ValueError('Review the blocked images before applying changes.')

        def refresh_approval(self, *_):
            try:
                self.review_readiness()
            except (KeyError, TypeError, ValueError) as exc:
                self.apply.setEnabled(False)
                self.apply.setToolTip(str(exc))
            else:
                from kim_review_ui import set_review_actionable

                set_review_actionable(self.apply, True)
                self.apply.setToolTip('')

        def accept(self):
            import os
            import sys
            import time

            timing = (
                os.environ.get('KIMNG_METADATA_TIMING') == '1'
                and self.spec['operation'] in (
                    'copyright', 'strip', 'date'
                )
            )
            started = time.perf_counter()

            try:
                approved = self.approved_review()

                if timing:
                    print(
                        'KIMNG_TIMING review approval: '
                        f'{time.perf_counter() - started:.3f}s',
                        file=sys.stderr,
                        flush=True,
                    )

                if (
                    self.spec['operation'] == 'strip'
                    and not self.spec.get('fixed_strip_mode', False)
                ):
                    def revalidate():
                        current = self.approved_review()

                        if current != approved:
                            raise ValueError('The reviewed plan changed.')

                        verify_plan(approved)

                    action = (
                        'Remove Metadata: '
                        + STRIP_MODE_LABELS[approved['config']['mode']]
                    )

                    result = confirm_frozen_review(
                        self, approved, action, revalidate
                    )

                    if result == 131:
                        return

                    if result != QDialog.Accepted:
                        return

                self.plan = approved
                self.excluded_entries = self.plan.get('excluded_entries', [])

            except Exception as exc:
                self.show_failure(str(exc))
                return

            super().accept()


        def edit_review_recipe(self):
            import copy
            import uuid

            from PySide6.QtWidgets import QMessageBox
            from kim_recipe_params import validate_authored
            from kim_recipe_dialog import make_editor_dialog

            if self.closing:
                return

            if self.recipe_editor is not None:
                self.recipe_editor.raise_()
                self.recipe_editor.activateWindow()
                return

            if (
                self.worker is not None
                or self.plan is None
                or self.destination_dirty
            ):
                QMessageBox.information(
                    self,
                    'Edit Recipe',
                    'Complete the current inspection before '
                    'editing the Recipe.',
                )
                return

            current = self.spec['config'].get('recipe')

            if not current:
                return

            draft = copy.deepcopy(current)

            # Preserve the exact resolved schema-4 operations.
            # Assign an independent User ID so the editor does
            # not select or modify the generic built-in Recipe.
            draft['id'] = 'user-' + uuid.uuid4().hex

            draft['name'] = (
                current['name'][:95] + ' copy'
            )

            draft.pop('folder', None)
            draft['dolphin_shortcut'] = False

            try:
                draft = validate_authored(draft)

                editor = make_editor_dialog(
                    self,
                    from_run=True,
                    files=list(self.spec['files']),
                    recipe=draft,
                )

            except (OSError, ValueError) as exc:
                QMessageBox.warning(
                    self, 'Edit Recipe', str(exc)
                )
                return

            self.recipe_editor = editor

            self.view.recipe_summary.edit_button.setEnabled(
                False
            )

            self.apply.setEnabled(False)

            if self.destination_controls is not None:
                self.destination_controls.setEnabled(False)

            # This editor is an editing handoff, not another
            # independent image-publication route.
            for attribute in (
                'choose_other_button',
                'run_selected_button',
                'choose_images_button',
            ):
                control = getattr(editor, attribute, None)

                if control is not None:
                    control.hide()
                    control.setEnabled(False)

            editor.finished.connect(
                self.review_recipe_editor_finished
            )

            editor.open()

        def review_recipe_editor_finished(self, result):
            from PySide6.QtWidgets import QMessageBox
            from kim_recipe_core import lookup_recipe
            from kim_recipe_params import (
                is_parameterized,
                resolve_recipe,
            )

            editor = self.recipe_editor
            self.recipe_editor = None

            if editor is None:
                return

            saved_id = getattr(
                editor.widget,
                'saved_recipe_id',
                None,
            )

            editor.deleteLater()

            self.view.recipe_summary.edit_button.setEnabled(
                True
            )

            if self.destination_controls is not None:
                self.destination_controls.setEnabled(True)

            changed = False

            if (
                result == QDialog.Accepted
                and saved_id
                and not self.closing
            ):
                try:
                    authored = lookup_recipe(saved_id)

                    if is_parameterized(authored):
                        raise ValueError(
                            'This Recipe requires parameter settings. '
                            'Run it through Recipes instead.'
                        )

                    concrete = resolve_recipe(authored)

                    conversion = next(
                        (
                            step for step in concrete['steps']
                            if step['op'] == 'image.convert'
                            and step.get('enabled', True)
                        ),
                        None,
                    )

                    if (
                        concrete['media'] != 'image'
                        or conversion is None
                    ):
                        raise ValueError(
                            'The edited Recipe requires an '
                            'enabled image conversion operation.'
                        )

                    answer = QMessageBox.question(
                        self,
                        'Use edited Recipe?',
                        'Use the saved Recipe for these images?\n\n'
                        'Review Changes will inspect the new outputs.',
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.Yes,
                    )

                    if answer == QMessageBox.Yes:
                        self.spec['config']['recipe'] = concrete

                        self.spec['config']['format'] = (
                            conversion['format']
                        )

                        # Keep the current review destination.
                        # Do not reuse observations from the
                        # previously reviewed Recipe.
                        self.conversion_cache.clear()
                        self.plan = None

                        self.apply.setEnabled(False)

                        self.view.recipe_summary.set_recipe(
                            concrete
                        )

                        changed = True
                        self.start_plan()

                except (OSError, ValueError) as exc:
                    QMessageBox.warning(
                        self, 'Use edited Recipe', str(exc)
                    )

            if not changed and not self.closing:
                if self.plan is not None:
                    self.view.show_plan(self.plan)
                    self.refresh_approval()

        def done(self, result):

            self.closing = True
            self.view.shutdown_thumbnails()
            super().done(result)

        def reject(self):
            self.view.cancel_thumbnails()
            self.closing = True
            self.initial_plan_pending = False

            if self.worker:
                self.worker.requestInterruption()
                self.apply.setEnabled(False)
            else:
                super().reject()

        def closeEvent(self, event):
            if self.worker:
                self.reject()
                event.ignore()
            else:

                event.accept()




    return PreviewView,PlanWorker,PreviewDialog



def build_resize_records(
    records, destination, affix, position
):
    """Build create-only Resize review records and filename seeds in-process."""
    reserved = DestinationReservations()
    updated = []
    seeds = {}

    from kim_settings_file import read_workflow_planning_preferences

    collision_policy = (
        read_workflow_planning_preferences()["collision_policy"]
    )

    for source, _, status, note in records:
        seed = derivative_filename_seed(
            source, affix, position
        )

        _, extension = split_name(seed)
        key = logical_absolute(source)
        seeds[key] = (seed, extension.lstrip('.'))

        target = ''

        if status == 'Ready':
            from kim_destination import CollisionSkippedError

            try:
                target, _ = allocate_derivative(
                    source,
                    seed,
                    destination,
                    reserved,
                    collision_policy=collision_policy,
                )
            except CollisionSkippedError as error:
                status = 'Skipped'
                note = str(error)
                target = ''
            except (OSError, ValueError) as error:
                status = 'Blocked'
                note = str(error)
                target = ''

        updated.append((source, target, status, note))

    return updated, seeds



@trace_span("review.compression.prepare", detail=False)
def build_compression_plan(
    policy, destination, affix, position, settings, sources, *,
    expected_identities=None, previous_plan=None,
    inspected_formats=None, inspected_auxiliary=None,
    inspected_fallback_warnings=None,
    excluded_entries=None,
    check_eligibility=True, collision_policy="number",
):
    """Construct one authoritative compression review plan in-process.

    Replanning filenames or changing output policy does not refresh an already
    inspected source identity. Qualified auxiliary observations from Settings
    are reusable only with the matching identity and format inventory.
    """
    from kim_compress_artifact import CompressionOptions
    from kim_compress_core import check_compression_eligibility
    from kim_destination import CollisionSkippedError

    if collision_policy not in ("number", "skip", "block"):
        raise ValueError("Invalid Compression collision policy.")

    if policy == 'overwrite':
        raise ValueError(
            'Overwrite publication is temporarily unavailable pending safe overwrite publication support.'
        )
    if policy != 'create':
        raise ValueError('Invalid compression policy.')

    options = CompressionOptions.from_args(*settings)

    expected = {}
    if expected_identities:
        for src_path, token in expected_identities.items():
            expected[logical_absolute(src_path)] = tuple(token)

    selected = [logical_absolute(source) for source in sources]

    if not selected or len(selected) != len(set(selected)):
        raise ValueError('Invalid compression source inventory.')

    if expected and set(expected) != set(selected):
        raise ValueError(
            'Compression settings and selected sources disagree.'
        )

    inspected = {
        logical_absolute(source): tuple(value)
        for source, value in (inspected_formats or {}).items()
    }
    aux_observed = {
        logical_absolute(source): bool(value)
        for source, value in (inspected_auxiliary or {}).items()
    }

    fallback_warnings = {
        logical_absolute(source): warning
        for source, warning in (inspected_fallback_warnings or {}).items()
    }
    if any(
        not isinstance(warning, str)
        or not aux_observed.get(source)
        or inspected.get(source, (None,))[0] != 'JPEG'
        for source, warning in fallback_warnings.items()
    ):
        raise ValueError('Compression fallback observations disagree with inspection.')

    if inspected and (
        set(inspected) != set(selected)
        or set(expected) != set(selected)
    ):
        raise ValueError('Compression inspection inventory disagrees with selection.')

    for coder, width, height in inspected.values():
        if (
            coder not in ('JPEG', 'PNG', 'WEBP', 'AVIF', 'JXL')
            or not isinstance(width, int)
            or not isinstance(height, int)
            or width <= 0
            or height <= 0
        ):
            raise ValueError('Invalid compression inspection result.')

    previous = {}
    if previous_plan is not None:
        if previous_plan.get('operation') != 'compress':
            raise ValueError('Invalid previous compression plan.')
        previous = {
            entry['source']: entry
            for entry in previous_plan['entries']
        }

    entries = []
    reserved = DestinationReservations()
    seen = set()

    for source in selected:
        checkpoint()

        entry = dict(
            source=source,
            target='',
            status='error',
            note='',
        )

        try:
            observed = identity(source)

            if (
                source in expected
                and tuple(observed[:5]) != expected[source]
            ):
                raise ValueError(
                    'Source changed since compression settings.'
                )

            if source in previous:
                original = previous[source].get('identity')

                if original != observed:
                    raise ValueError(
                        'Source changed since compression review opened.'
                    )

                observed = original

            source_key = tuple(observed[:2])

            if source_key in seen:
                raise ValueError('Duplicate physical compression source.')

            seen.add(source_key)

            entry['identity'] = observed

            if check_eligibility:
                # Identity was checked against settings and any previous
                # review above. Reuse only the associated inspection.
                prev_entry = previous.get(source)
                auxiliary = None
                entry_warnings = []

                if source in inspected:
                    coder, width, height = inspected[source]
                    if source in aux_observed:
                        auxiliary = aux_observed[source]
                    elif coder != 'JPEG':
                        auxiliary = False
                    if source in fallback_warnings:
                        if fallback_warnings[source]:
                            entry_warnings = [fallback_warnings[source]]
                    elif coder == 'JPEG' and auxiliary is True:
                        observed_fallbacks = []
                        check_compression_eligibility(
                            Path(source),
                            tuple(observed[:5]),
                            observe_fallback=observed_fallbacks.append,
                        )
                        if observed_fallbacks:
                            entry_warnings = [
                                str(observed_fallbacks[-1]['warning'])
                            ]
                elif (
                    prev_entry
                    and prev_entry.get('status') in ('change', 'skip')
                    and prev_entry.get('format')
                    and prev_entry.get('dimensions')
                ):
                    coder = prev_entry['format']
                    width, height = prev_entry['dimensions']
                    auxiliary = prev_entry.get('auxiliary_preservation')
                    entry_warnings = [
                        str(w) for w in (prev_entry.get('warnings') or ())
                    ]
                else:
                    observed_aux = []
                    observed_fallbacks = []
                    coder, width, height = check_compression_eligibility(
                        Path(source),
                        tuple(observed[:5]),
                        observe_auxiliary=observed_aux.append,
                        observe_fallback=observed_fallbacks.append,
                    )
                    if observed_aux:
                        auxiliary = bool(observed_aux[-1])
                    if observed_fallbacks:
                        entry_warnings = [
                            str(observed_fallbacks[-1]['warning'])
                        ]

                entry['format'] = coder
                if coder in ('WEBP', 'JXL'):
                    entry['encoding_key'] = list(options.encoding_key(coder))
                entry['dimensions'] = [width, height]
                entry['preview_source'] = {
                    'format': coder,
                    'width': width,
                    'height': height,
                    'frames': 1,
                    'animated': False,
                }
                if auxiliary is not None:
                    entry['auxiliary_preservation'] = bool(auxiliary)
                if entry_warnings:
                    entry['warnings'] = entry_warnings
                    entry['preservation_class'] = PARTIAL

            seed = derivative_filename_seed(
                source, affix, position
            )

            target, snapshot = allocate_derivative(
                source,
                seed,
                destination,
                reserved,
                collision_policy=collision_policy,
            )

            note = 'Will create a compressed copy.'
            description = options.description(entry.get('format'))
            if description:
                note += ' ' + description + '.'

            entry.update(
                target=target,
                destination=snapshot,
                publication=policy,
                status='change',
                note=note,
            )

        except CollisionSkippedError as error:
            entry.update(
                status='skip',
                target='',
                note=str(error),
                skip_reason=str(error),
            )

        except (OSError, ValueError) as error:
            entry['error'] = str(error)
            entry['note'] = str(error)
            entry.pop('preservation_class', None)

        entries.append(entry)

    normalized_excluded = []
    seen_excluded = set(selected)
    for item in excluded_entries or ():
        src = logical_absolute(item['source'])
        if src in seen_excluded:
            continue
        seen_excluded.add(src)
        reason = str(
            item.get('error')
            or item.get('note')
            or item.get('skip_reason')
            or 'Excluded during settings inspection.'
        )
        raw_id = item.get('identity')
        clean_id = ()
        if isinstance(raw_id, (tuple, list)) and len(raw_id) == 5:
            try:
                clean_id = tuple(int(part) for part in raw_id)
            except (TypeError, ValueError):
                clean_id = ()
        excluded_record = {
            'source': src,
            'target': '',
            'status': 'error',
            'error': reason,
            'note': reason,
        }
        if clean_id:
            excluded_record['identity'] = clean_id
        normalized_excluded.append(excluded_record)

    return dict(
        operation='compress',
        policy=policy,
        config={
            'options': list(settings),
            'collision_policy': collision_policy,
        },
        total=len(entries),
        entries=entries,
        excluded_entries=normalized_excluded,
    )


@trace_span("review.compression.rows", detail=False)
def compression_review_records(plan):
    """Derive presentation records without a second plan format."""
    def _record(entry):
        warnings = tuple(entry.get('warnings') or ())
        status = {
            'change': classify_preservation(blocked=False, warnings=warnings),
            'skip': 'Skipped',
            'error': BLOCKED,
        }[entry['status']]
        note = entry.get('note', '')
        if warnings:
            warning_text = '; '.join(str(w) for w in warnings)
            note = f'{note}; {warning_text}' if note and warning_text not in note else (note or warning_text)
        return (
            entry['source'],
            entry.get('target', ''),
            status,
            note,
            tuple(entry.get('identity', ())[:5]),
        )

    records = [_record(entry) for entry in plan['entries']]
    for entry in plan.get('excluded_entries') or ():
        reason = (
            entry.get('note')
            or entry.get('error')
            or 'Excluded during settings inspection.'
        )
        raw_id = entry.get('identity')
        clean_id = (
            tuple(raw_id)
            if isinstance(raw_id, (tuple, list)) and len(raw_id) == 5
            else ()
        )
        records.append((
            entry['source'],
            '',
            'Excluded',
            reason,
            clean_id,
        ))
    return records




def replan_review_destinations(
    records, identities, seeds, destination, *,
    collision_policy="number",
):
    """Reallocate reviewed names without reinspecting image pixels.

    Reject destination edits that cannot preserve the reviewed
    inventory under the selected collision policy.
    """
    reserved = DestinationReservations()
    updated = []
    snapshots = {}

    for source, _, status, note in records:
        source_key = logical_absolute(source)

        if status == 'Blocked':
            updated.append((source, '', status, note))
            continue

        if identity(source_key) != list(identities[source_key]):
            raise ValueError(
                'Source changed since review opened: ' + source
            )

        if status not in (FULL, PARTIAL):
            updated.append((source, '', status, note))
            continue

        seed, extension = seeds[source_key]

        if extension and not seed.endswith('.' + extension):
            raise ValueError('Invalid derivative filename extension.')

        target, snapshot = allocate_derivative(
            source_key, seed, destination, reserved,
            collision_policy=collision_policy,
        )

        snapshots[source_key] = snapshot
        updated.append((source, target, status, note))

    return updated, snapshots
