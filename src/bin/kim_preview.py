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
from kim_review_classification import BLOCKED, FULL, PARTIAL, classify_preservation
from kim_destination import (
    DestinationReservations,
    absolute,
    allocate,
    allocate_derivative,
    derivative_filename_seed,
    logical_absolute,
    physical_target_key,
    split_name,
    target_snapshot,
)
from kim_plan_validation import (
    BasePlanEntry, ReviewPlan, approved_targets_digest, preservation_approval_digest,
    verify_plan as _verify_plan,
)
from kim_process import (
    PNG_SIGNATURE, checkpoint, identity, inspection_context, inspection_path,
    is_psd_header, png_review_features, run_process, webp_review_features,
    trace_clock, trace_count, trace_interval, trace_milestone, trace_phase_scope, trace_span,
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
    dji_makernote_warnings = []
    if mode == 'gps' and not do_ai and Path(entry['source']).suffix.lower() in ('.jpg', '.jpeg', '.jpe'):
        from kim_metadata_reader import auxiliary_metadata_diagnostic, embedded_fields
        metadata_warnings = []
        fields = embedded_fields(
            entry['source'], tags,
            warnings=metadata_warnings,
            structured=False,
        )
        if metadata_warnings:
            from kim_jpeg_gainmap import GainMapError, inspect_dependent_thumbnail_mpf
            from kim_metadata_execution import jpeg_preservation_data
            try:
                observed = inspect_dependent_thumbnail_mpf(jpeg_preservation_data(entry['source']))
            except (GainMapError, OSError, ValueError):
                observed = {}
            if observed.get('camera') != 'dji' or any(
                auxiliary_metadata_diagnostic(w) != 'makernotes_offsets'
                for w in metadata_warnings
            ):
                raise ValueError('Metadata inspection warning: ' + '; '.join(metadata_warnings))
            dji_makernote_warnings = list(dict.fromkeys(metadata_warnings))
        data = dict(fields)
        if len(fields) != len(data):
            raise ValueError('Repeated metadata fields cannot be represented by this planner.')
    elif mode == 'gps':
        from kim_metadata_reader import embedded_fields

        fields = embedded_fields(
            entry['source'], tags, structured=False,
        )
        data = dict(fields)
        if len(fields) != len(data):
            raise ValueError(
                'Repeated metadata fields cannot be represented by this planner.'
            )
    else:
        data = read_metadata(entry['source'], tags)
    if dji_makernote_warnings:
        entry['warnings'].extend('ExifTool warning: ' + w for w in dji_makernote_warnings)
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
        not heif and not tiff_recompression and config.get('tiff_compression', 'auto') not in ('jpeg', 'group4') and png_depth == 'auto' and webp_mode == 'auto' and jxl_mode == 'auto' and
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

    if output == 'HDR':
        from kim_image_encoding import hdr_encoder_available
        if not hdr_encoder_available():
            raise InapplicableConversion(
                'The installed FFmpeg build does not provide the Radiance HDR encoder.'
            )
    if output == 'HDR' and not xcf:
        from kim_image_encoding import qualify_hdr_source
        try:
            qualify_hdr_source(
                Path(entry['source']), tuple(entry['identity'][:5]),
                input_format)
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc

        entry['warnings'].append(
            'Radiance HDR: linear-light RGBE (32-bit_rle_rgbe) without alpha. '
            'Color conversion may round samples. SDR conversion does not create '
            'HDR detail. Embedded photographic metadata may not be retained.'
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

        from kim_image_encoding import conversion_dds_compression
        dds_mode = conversion_dds_compression(config)
        entry['warnings'].append(
            'DDS: lossless uncompressed 24-bit RGB / 32-bit RGBA; one surface '
            'without mipmaps. Embedded photographic metadata is not guaranteed '
            'to survive.'
            if dds_mode == 'none' else
            'DDS: lossy DXT1/DXT5 texture compression; one surface without '
            'mipmaps. Color detail may change. Embedded photographic '
            'metadata is not guaranteed to survive.'
        )

    from kim_image_encoding import qualify_tiff_recompression, tiff_recompression_requested, qualify_tiff_jpeg, qualify_tiff_group4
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
    if config.get('tiff_compression') == 'group4' and not xcf:
        try:
            qualify_tiff_group4(Path(entry['source']), tuple(entry['identity'][:5]))
        except ValueError as exc:
            from kim_process import ProcessError
            if isinstance(exc, ProcessError):
                raise
            raise InapplicableConversion(str(exc)) from exc
        entry['warnings'].append(
            'CCITT Group4 TIFF: lossless 1-bit bilevel compression. '
            'The original is preserved.'
        )
    if tiff_recompression_requested(config, input_format, frames, animated):
        facts = entry['preview_source']
        try:
            pages = qualify_tiff_recompression(
                Path(entry['source']), tuple(entry['identity'][:5]),
                frames, (facts['width'], facts['height']), config=config,
            )
            if len(pages[0]) == 8:
                representation = {
                    1: 'unsigned integer',
                    2: 'signed integer',
                    3: 'floating-point',
                }[pages[0][7]]
                entry['warnings'].append(
                    f'Native 32-bit {representation} TIFF: '
                    'exact sample preservation using libvips.'
                )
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
            + 'Supported RGB and grayscale profiles and portable EXIF, GPS and XMP metadata will be retained and verified. '
            'Native IPTC-IIM, proprietary camera and unqualified metadata may be omitted; '
            'image geometry metadata is normalized.'
        )
        if heif_alpha:
            entry['warnings'].append(
                f'Transparency: exact {heif[2]}-bit alpha preservation; color encoding remains lossy.'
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
                                        with trace_phase_scope("inspection", default_only=True):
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

    plan['preservation_digest'] = preservation_approval_digest(plan)
    plan['approved_targets_digest'] = approved_targets_digest(plan)
    _verify_plan(plan)
    return plan


def classified_plan_inventory(plan, operation, policy, config, sources):
    """Validate the final review against the requesting invocation."""
    if operation == 'resize' and 'preservation_digest' not in plan:
        raise ValueError('Missing reviewed preservation disclosures; review a fresh plan.')
    if operation == 'resize' and 'approved_targets_digest' not in plan:
        raise ValueError('Missing approved output targets; review a fresh plan.')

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
    from kim_plan_validation import approved_targets_digest

    approved['preservation_digest'] = preservation_approval_digest(approved)
    approved['approved_targets_digest'] = approved_targets_digest(approved)
    _verify_plan(approved)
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

    from kim_plan_validation import approved_targets_digest

    approved['preservation_digest'] = preservation_approval_digest(approved)
    approved['approved_targets_digest'] = approved_targets_digest(approved)
    _verify_plan(approved)
    return approved


def save_plan(path,plan):
    _verify_plan(plan); Path(path).write_text(json.dumps(plan,ensure_ascii=True))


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
    count = min(table.model().rowCount(), maximum_rows)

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
        TIFF_PREDICTOR_CHOICES, conversion_tiff_predictor,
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
        if config.get('format', '').lower() == 'dds' and config.get('dds_compression') == 'none':
            return ' (Uncompressed)'
        return ''
    label = next(label for label, value in TIFF_COMPRESSION_CHOICES if value == mode)
    predictor = conversion_tiff_predictor(config)
    if predictor != 'auto':
        predictor_label = next(
            title for title, value in TIFF_PREDICTOR_CHOICES
            if value == predictor
        )
        label += ', predictor: ' + predictor_label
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
    from kim_preview_ui import qt_classes as _qt_classes
    return _qt_classes()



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
