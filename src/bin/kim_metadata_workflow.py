#!/usr/bin/env python3
"""Own existing Strip Metadata and creator/copyright/usage review and execution."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

import argparse
import os
from pathlib import Path
import re
import sys

from kim_metadata_execution import (
    checked_metadata_tool, color_profiles, execute_metadata_batch, execute_staged_metadata,
    image_fingerprint, verify_encoded_data, verify_metadata_scope, verify_preservation, write_exiftool,
)
from kim_process import _apng_result, open_inspection_fd, source_token, stage
from kim_recipe_image import AI_TAGS, COPYRIGHT_TAGS, GPS_TAGS, copyright_settings, literal_settings


_DIGITAL_SOURCE = 'XMP-iptcExt:DigitalSourceType'
_RIGHTS_TAGS = {tag for tags in COPYRIGHT_TAGS.values() for tag in tags}
_FULL_REMOVAL_CHECKS = (
    '-IPTC:all', '-XMP:all', '-Comment', '-EXIF:Artist', '-EXIF:Copyright',
    '-EXIF:DateTimeOriginal', '-EXIF:UserComment', '-EXIF:ImageDescription', '-GPS:all',
)
_RAW_EXTENSIONS = {
    '.dng', '.cr2', '.cr3', '.nef', '.arw', '.raf', '.orf', '.rw2',
    '.pef', '.srw', '.3fr', '.iiq', '.kdc', '.x3f',
}
_NATIVE_FORMATS = {'png', 'apng', 'jpeg', 'webp', 'gif'}
_BMFF_FORMATS = {'HEIC', 'HEIF', 'AVIF'}


def _assert_removed(output, queries):
    from kim_metadata_reader import embedded_fields

    if embedded_fields(output, queries):
        raise ValueError('Could not verify the reviewed metadata removal.')


def _native_strip(snapshot, output, fmt, mode, remove_ai):
    arguments = ['--mode', mode] if fmt in ('png', 'apng') else ['--format', fmt]
    if fmt in ('png', 'apng'):
        module = 'kim_png_metadata.py'
        if remove_ai:
            arguments.append('--remove-ai')
    else:
        module = 'kim_gif_metadata.py' if fmt == 'gif' else 'kim_jpeg_webp_metadata.py'

    report = checked_metadata_tool([
        sys.executable, '-B', str(Path(__file__).with_name(module)), *arguments,
        '--input', str(snapshot), '--output', str(output),
    ])
    match = re.fullmatch(rb'removed=([0-9]+) bytes=[0-9]+->[0-9]+\s*', report)
    if not match or not output.is_file() or not output.stat().st_size:
        raise ValueError('The metadata engine did not produce a verified output.')
    return bool(int(match.group(1)))


def _animation_signature(path):
    fd = open_inspection_fd(path)
    try:
        return _apng_result(fd, 'apng-signature')
    finally:
        os.close(fd)


def _prepare_strip(plan, entry, snapshot, output):
    mode = plan['config']['mode']
    if mode not in ('all', 'gps', 'ai'):
        raise ValueError('Unsupported reviewed removal mode.')
    remove_ai = mode == 'ai' or plan['config'].get('remove_ai') == 'true'
    fmt = entry['metadata_format']
    png = fmt in ('png', 'apng')
    if png and snapshot.suffix.lower() not in ('.png', '.apng'):
        raise ValueError('PNG metadata filtering requires a PNG or APNG filename.')
    if snapshot.suffix.lower() in ('.png', '.apng') and not png:
        raise ValueError('The selected PNG filename does not match the source container.')

    stage('Inspecting original image and color')
    pixels = image_fingerprint(snapshot)
    if png:
        from kim_png_metadata import icc_chunks

        profile = icc_chunks(snapshot.read_bytes())
        animation = _animation_signature(snapshot)
        changed = _native_strip(snapshot, output, fmt, mode, remove_ai)
        if (image_fingerprint(output) != pixels or icc_chunks(output.read_bytes()) != profile
                or _animation_signature(output) != animation):
            raise ValueError('PNG image, color profile or animation timing changed.')
        verify_encoded_data(snapshot, output, fmt.upper())
        if changed and mode != 'all':
            tags = list(GPS_TAGS) if mode == 'gps' else []
            if remove_ai:
                tags.extend(AI_TAGS)
                # Only the planner's recognized AI classification may be removed.
                from kim_metadata_reader import embedded_fields
                types = embedded_fields(snapshot, ['-XMP-iptcExt:DigitalSourceType'])
                if types and all(isinstance(v, str) and v.rsplit('/', 1)[-1] in (
                    'trainedAlgorithmicMedia', 'compositeWithTrainedAlgorithmicMedia', 'algorithmicMedia'
                ) for _, v in types):
                    tags.append(_DIGITAL_SOURCE)
            verify_metadata_scope(snapshot, output, ['-' + tag + '=' for tag in tags], removal=True)
        return mode == 'all' or changed

    jpeg_verification = None
    reference = snapshot
    original_profiles = None
    profiles = color_profiles(snapshot) if mode == 'all' else None
    coder = pixels.split(None, 1)[0].decode('ascii')
    if coder.lower() in _NATIVE_FORMATS and coder.lower() != fmt:
        raise ValueError('Image decoders disagree on the metadata container.')
    if mode == 'all' and fmt in ('jpeg', 'webp', 'gif'):
        changed = _native_strip(snapshot, output, fmt, mode, False)
        verify_preservation(snapshot, output, pixels, profiles)

        if not changed:
            if snapshot.read_bytes() != output.read_bytes():
                raise ValueError(
                    'Native removal reported an inconsistent result.'
                )
            return False

        return True

    if mode == 'all':
        # Preserve the old generic writer's orientation and ICC policy.
        checked_metadata_tool([
            'exiftool', '-all=', '-tagsfromfile', str(snapshot), '-icc_profile',
            '-Orientation', '-o', str(output), '--', str(snapshot),
        ], reject_diagnostics=True)
        _assert_removed(output, _FULL_REMOVAL_CHECKS)
    else:
        allowed = set(GPS_TAGS if mode == 'gps' else ())
        if remove_ai:
            allowed.update((*AI_TAGS, _DIGITAL_SOURCE))
        assignments = entry['args']
        scoped_assignments = {'-' + field + '=' for field in allowed}
        if not assignments or any(tag not in scoped_assignments for tag in assignments):
            raise ValueError('Invalid reviewed selective removal.')
        if fmt == 'jpeg' and mode == 'gps' and not remove_ai:
            from kim_metadata_execution import gps_unsigned_reference

            reference = gps_unsigned_reference(
                snapshot,
                snapshot.with_name('unsigned' + snapshot.suffix),
                entry,
            )

            if reference != snapshot:
                original_profiles = color_profiles(snapshot)

        write_exiftool(reference, output, assignments, removal=True)

        if fmt == 'jpeg' and mode == 'gps' and not remove_ai:
            from kim_metadata_execution import normalize_staged_gps_mpf

            normalize_staged_gps_mpf(reference, output)

        source_identity = source_token(snapshot.lstat())
        output_identity = source_token(output.lstat())

        if fmt == 'jpeg' and mode == 'gps' and not remove_ai:
            from kim_metadata_execution import JPEGMetadataVerification

            jpeg_verification = JPEGMetadataVerification(
                reference, output, gps=True
            )
            jpeg_verification.verify_encoded()

        source_profiles, output_profiles = verify_metadata_scope(
            reference, output, assignments,
            removal=True, encoded_format=fmt.upper(),
            jpeg_verification=jpeg_verification,
            capture_profiles=True,
        )

    encoded_format = fmt.upper()
    if coder in _BMFF_FORMATS and encoded_format not in _BMFF_FORMATS:
        raise ValueError('Image decoders disagree on the encoded format.')
    if coder == 'TIFF' and encoded_format != 'TIFF':
        raise ValueError('The TIFF source format could not be established.')
    if mode == 'all':
        verify_preservation(
            snapshot, output, pixels, profiles,
            encoded_format=encoded_format,
        )
    else:
        stage('Verifying image and color preservation')
        if (
            image_fingerprint(output) != pixels
            or output_profiles != source_profiles
            or (
                original_profiles is not None
                and output_profiles != original_profiles
            )
        ):
            raise ValueError(
                'The metadata edit changed decoded pixels or color information.'
            )
        if jpeg_verification is not None:
            jpeg_verification.check_identity()
        else:
            verify_encoded_data(snapshot, output, encoded_format)

        if source_token(snapshot.lstat()) != source_identity:
            raise ValueError('Private source changed during verification.')
        if source_token(output.lstat()) != output_identity:
            raise ValueError('Private output changed during verification.')
    return True


def _prepare_rights(entry, snapshot, output):
    from kim_recipe_image import NO_LEGACY_IPTC
    from kim_metadata_execution import metadata_assignment_target

    fmt = entry['metadata_format']
    allowed = {
        metadata_assignment_target(tag)
        for tag in _RIGHTS_TAGS
        if fmt not in NO_LEGACY_IPTC
        or not tag.startswith('IPTC:')
    }
    assignments = entry['args']
    for assignment in assignments:
        tag, delimiter, value = assignment.partition('=')
        if not delimiter or not value or not tag.startswith('-') or tag[1:] not in allowed:
            raise ValueError('Invalid reviewed creator, copyright or usage assignment.')
    if not assignments:
        raise ValueError('No reviewed creator, copyright or usage assignments.')

    stage('Inspecting original decoded image')
    pixels = image_fingerprint(snapshot)

    coder = pixels.split(None, 1)[0].decode('ascii')
    approved = fmt.upper()
    if coder != approved and not {coder, approved} <= _BMFF_FORMATS:
        raise ValueError('Image decoders disagree on the rights-edit container.')
    write_exiftool(snapshot, output, assignments)

    from kim_metadata_execution import verify_metadata_edit

    verify_metadata_edit(
        snapshot, output, assignments,
        pixels,
        encoded_format=approved,
    )
    return True


def execute_metadata(plan, *, cancelled, progress, finished, original_update_authorized=False):
    operation = plan['operation']
    if operation not in ('strip', 'copyright') or plan['policy'] not in ('create', 'overwrite'):
        raise ValueError('Expected a reviewed metadata action.')
    overwrite = plan['policy'] == 'overwrite'
    if overwrite and not original_update_authorized:
        raise ValueError('Original metadata changes require explicit authorization.')

    def apply(entry):
        if Path(entry['source']).suffix.lower() in _RAW_EXTENSIONS:
            raise ValueError('Camera RAW metadata writing is unsupported.')
        if (entry['publication'] == 'overwrite') != overwrite:
            raise ValueError('Metadata publication no longer matches the reviewed policy.')

        def prepare(snapshot, output):
            if operation == 'strip':
                return _prepare_strip(plan, entry, snapshot, output)
            return _prepare_rights(entry, snapshot, output)

        return execute_staged_metadata(entry, prepare, original_update_authorized=original_update_authorized)

    return execute_metadata_batch(plan, apply, cancelled=cancelled, progress=progress, finished=finished)


def run_metadata_worker(title, plan, work):
    from PySide6.QtCore import QThread, Signal
    from kim_job import (
        BatchProgressController, create_job_progress_dialog,
    )

    class Worker(QThread):
        progress = Signal(int, int, str, str)
        completed = Signal(object)

        def __init__(self):
            super().__init__()
            self.results = []
            self.error = None

        def record_result(self, result):
            self.results.append(result)
            self.completed.emit(result)

        def run(self):
            try:
                work(cancelled=self.isInterruptionRequested,
                     progress=self.progress.emit, finished=self.record_result)
            except Exception as exc:
                self.error = str(exc)

    total = len(plan['entries'])
    dialog = create_job_progress_dialog('Preparing reviewed changes', 'Cancel', 0, total)
    dialog.setWindowTitle('KIMng - ' + title)
    controller = BatchProgressController(dialog, title, total)
    worker = Worker()
    worker.progress.connect(controller.progressed)
    worker.completed.connect(controller.item_finished)
    controller.run(worker)
    return worker.results, worker.error, dialog.completion_active


def run_metadata_progress(title, plan, excluded, work):
    from kim_job import (
        build_batch_result, present_batch_completion,
        published_batch_outputs,
    )
    import os
    import sys
    import time

    timing = os.environ.get('KIMNG_METADATA_TIMING') == '1'
    started = time.perf_counter()

    results, error, active = run_metadata_worker(title, plan, work)

    if timing:
        print(
            'KIMNG_TIMING metadata worker: '
            f'{time.perf_counter() - started:.3f}s',
            file=sys.stderr,
            flush=True,
        )

    completion_started = time.perf_counter()
    scheduled = [entry['source'] for entry in plan['entries'] if entry['status'] == 'change']
    observed = {row['source'] for row in results}
    summary = build_batch_result(
        title, excluded, scheduled, results,
        stopped=not error and any(source not in observed for source in scheduled),
        error=error,
    )
    present_batch_completion(
        summary,
        outputs=published_batch_outputs(plan['entries'], results),
        active=active,
        force_report=bool(error),
    )
    if timing:
        print(
            'KIMNG_TIMING completion presentation '
            '(includes report dismissal): '
            f'{time.perf_counter() - completion_started:.3f}s',
            file=sys.stderr,
            flush=True,
        )

    if summary['stopped']:
        return 130
    return int(bool(summary['failed'] or summary['excluded'] or summary['groups']['diagnostic']))


def parse_arguments(argv):
    command, *arguments = argv
    parser = argparse.ArgumentParser(prog='kim_all ' + command)
    parser.add_argument('--interactive', action='store_true')
    if command == 'stripmeta':
        parser.add_argument('--mode', choices=('all', 'gps', 'ai'), default=None)
        parser.add_argument('--remove-ai', action='store_true')
    elif command == 'copyright':
        parser.add_argument('--creator')
        parser.add_argument('--copyright', dest='notice')
        parser.add_argument('--usage-rights', dest='rights')
        parser.add_argument('--year')
    else:
        parser.error('Choose stripmeta or copyright.')
    parser.add_argument('files', nargs='*')
    boundary = arguments.index('--') if '--' in arguments else len(arguments)
    args = parser.parse_intermixed_args(arguments[:boundary])
    args.files.extend(arguments[boundary + 1:])
    if not args.files:
        parser.error('Select one or more local images.')
    args.command = command
    return args


def output_seeds(operation, files, settings, remove_ai=False):
    from kim_preview import split_name
    from kim_settings_file import validated_affix, affix_position

    def affix(label):
        value = settings['KIM_AFFIX_' + label.upper()]
        return validated_affix(value, label)

    def seeds(label, add_ai=False):
        tag = affix(label) + ('_' + affix('ai') if add_ai else '')
        prefix = affix_position(settings['KIM_NAME_AFFIX_POSITION']) == 'prefix'
        result = []
        for path in files:
            stem, extension = split_name(path)
            name = (tag + '_' + stem if prefix else stem + '_' + tag) + extension
            result.append(str(Path(path).with_name(name)))
        return result

    if operation == 'copyright':
        return {'seeds': seeds('copyright')}
    modes = {'all': seeds('stripped'), 'gps': seeds('gps', remove_ai), 'ai': seeds('ai')}
    return {'strip_seeds': modes, 'seeds': modes['all']}


def resolve_rights_configuration(args):
    """Resolve inherited Rights defaults and explicit request overrides."""
    config = dict(copyright_settings())

    supplied = {
        key: getattr(args, key)
        for key in ('creator', 'notice', 'rights')
        if getattr(args, key, None) is not None
    }

    config.update(supplied)

    explicit_year = getattr(args, 'year', None)

    year = (
        config.get('year', '')
        if explicit_year is None
        else explicit_year
    )

    if year and (
        not isinstance(year, str)
        or not re.fullmatch(r'[0-9]{4}', year)
    ):
        raise ValueError('Copyright year must have four digits.')

    config['year'] = year or ''

    return config, supplied


def run(args, *, force_create=False):
    from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
    from kim_preview import identity, logical_absolute, qt_classes

    from kim_selection import selected_images
    args.files = selected_images(args.files)
    if not args.files:
        return 0
    is_strip = args.command == 'stripmeta'
    operation = 'strip' if is_strip else 'copyright'
    title = 'Remove Metadata' if is_strip else 'Set creator/copyright/usage'
    files = [logical_absolute(path) for path in args.files]
    if any(character in path or character in str(Path(path).parent.resolve(strict=True))
           for path in files for character in '\r\n'):
        raise ValueError('Paths containing line breaks are unsupported.')
    if len(files) != len({tuple(identity(path)[:2]) for path in files}):
        raise ValueError('The same source was selected more than once.')
    settings = literal_settings({
        'KIM_POLICY': 'prompt', 'KIM_NAME_AFFIX_POSITION': 'suffix',
        'KIM_AFFIX_STRIPPED': 'stripped', 'KIM_AFFIX_GPS': 'gps',
        'KIM_AFFIX_AI': 'ai', 'KIM_AFFIX_COPYRIGHT': 'copyright',
    })
    privacy_profile = None
    effective_remove_ai = args.remove_ai if is_strip else False

    if is_strip:
        effective_mode = args.mode
        if effective_mode is None:
            if args.interactive:
                try:
                    from kim_settings_file import read_active_privacy_profile
                    privacy_profile = read_active_privacy_profile()
                except (OSError, ValueError):
                    privacy_profile = None
                if privacy_profile and not privacy_profile.get('additional_fields'):
                    strategy = privacy_profile['strategy']
                    fields = privacy_profile['fields']
                    if strategy == 'selected' and fields == ('gps',):
                        effective_mode = 'gps'
                    elif strategy == 'selected' and fields == ('ai',):
                        effective_mode = 'ai'
                    elif strategy == 'selected' and set(fields) == {'gps', 'ai'}:
                        effective_mode = 'gps'
                        effective_remove_ai = True
                    elif strategy == 'except' and not fields:
                        effective_mode = 'all'

                if (
                    privacy_profile is not None
                    and effective_mode is None
                    and privacy_profile['name'] != 'Preserve metadata'
                ):
                    choices = (
                        'Remove GPS metadata',
                        'Remove AI metadata',
                        'Remove all metadata',
                    )

                    choice, accepted = QInputDialog.getItem(
                        None,
                        'KIMng - Remove Metadata',
                        'The active privacy profile cannot yet be '
                        'applied in full. Choose a removal mode:',
                        choices,
                        0,
                        False,
                    )

                    if not accepted:
                        return 130

                    effective_mode = dict(zip(
                        choices, ('gps', 'ai', 'all')
                    ))[choice]

                    privacy_profile = None

            if effective_mode is None:
                effective_mode = 'all'
        config = {
            'mode': effective_mode,
            'remove_ai': 'true' if effective_remove_ai else 'false',
        }
        if privacy_profile is not None:
            config['privacy_profile_name'] = privacy_profile['name']
        open_settings = False
        create_only = args.interactive
    else:
        config, supplied = resolve_rights_configuration(args)
        open_settings = args.interactive or (not supplied and not any(config[k] for k in ('creator', 'notice', 'rights')))
        create_only = open_settings

    policy = 'create'
    if (
        not force_create
        and not create_only
        and settings['KIM_POLICY'] != 'create'
    ):
        choices = ('Create separate images', 'Update selected originals')
        value, accepted = QInputDialog.getItem(None, 'KIMng - ' + title, 'Save changes',
                                               choices, editable=False)
        if not accepted:
            return 130
        if value == choices[1]:
            policy = 'overwrite'

    if policy == 'create':
        from kim_destination import initial_derivative_destination

        config['directory'] = initial_derivative_destination()

    while True:
        if open_settings:
            from kim_action_dialog import ActionDialog

            dialog = ActionDialog('copyright', files, policy='create')
            for key in ('creator', 'notice', 'rights'):
                dialog.fields[key].setText(config[key])
            dialog.refresh()
            if dialog.exec() != QDialog.Accepted:
                return 130
            config.update(zip(('creator', 'notice', 'rights'), dialog.values))
        elif not is_strip and not any(config[key] for key in ('creator', 'notice', 'rights')):
            raise ValueError('Enter at least one creator, copyright or usage value.')

        review = qt_classes()[2](dict(
            operation=operation, policy=policy, files=files, config=config,
            fixed_strip_mode=is_strip and not args.interactive,
            allow_metadata_exclusion=True, metadata_settings=open_settings,
            **output_seeds(
                operation, files, settings,
                is_strip and effective_remove_ai,
            ),
        ))
        outcome = review.exec()
        if outcome != 131:
            break
        if review.destination_lifecycle is not None:
            config['directory'] = review.destination_lifecycle.directory

    if outcome != QDialog.Accepted:
        return 1 if review.failure else 130
    plan = review.plan
    overwrite = policy == 'overwrite'
    if plan['operation'] != operation or plan['policy'] != policy:
        raise ValueError('The approved metadata action changed.')
    if overwrite and QMessageBox.warning(
        None, 'Confirm updating originals', 'Apply the reviewed metadata changes to the selected originals?',
        QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
    ) != QMessageBox.Yes:
        return 130

    return run_metadata_progress(
        title, plan, review.excluded_entries,
        lambda **callbacks: execute_metadata(plan, original_update_authorized=overwrite, **callbacks),
    )


def remove_gps_from_images(paths):
    """Open the existing reviewed GPS removal workflow, create-only."""
    if not paths:
        return 130

    args = parse_arguments([
        'stripmeta', '--mode', 'gps', '--', *map(str, paths)
    ])

    return run(args, force_create=True)


def main(argv=None):
    from PySide6.QtWidgets import QApplication, QMessageBox

    args = parse_arguments(list(sys.argv[1:] if argv is None else argv))
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    try:
        return run(args)
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, 'KIMng - Metadata', str(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
