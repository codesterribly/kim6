"""Rotation and reflection through kim_transform.py and kim_image_encoding.py."""
import os
import base64
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from support import Workspace
from test_stripmeta import ICC_PROFILE

SRC_BIN = Path(__file__).resolve().parents[1] / "src/bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))


def _rotated_output(source, tag="rotated"):
    if source.suffix:
        return source.with_name(f"{source.stem}_{tag}{source.suffix}")
    return source.with_name(f"{source.name}_{tag}")


def reviewed_transform(sources, action, argument, **callbacks):
    from kim_image_encoding import execute_reviewed_image_batch
    from kim_jpeg_lossless import plan_lossless_transform
    from kim_preview import base_entry, finish_entry

    rotate = action == 'rotate'
    operation = 'rotate-batch' if rotate else 'transform'
    key = 'angle' if rotate else 'flip'
    entries = []
    selections = {}
    targets = {}
    for source in sources:
        entry = base_entry(source)
        entry['atime_ns'] = source.stat().st_atime_ns
        command = ('-auto-orient' if argument == 'EXIF' else '-rotate') if rotate else '-' + argument
        method = plan_lossless_transform(source, command, argument if command == '-rotate' else '')
        entry[key] = argument
        entry.update(method=method.method, preservation_class=method.preservation_class,
                     exif_orientation=method.exif_orientation)
        if method.preservation is not None:
            entry['preservation'] = method.preservation
        target = str(_rotated_output(source))
        finish_entry(entry, target, 'create')
        entries.append(entry)
        selections[str(source)] = {'action': argument, 'method': method.method}
        targets[str(source)] = target
    plan = dict(operation=operation, policy='create', config={'destination': ''}, total=len(entries),
                entries=entries, excluded_entries=[], destination='')
    request = dict(operation=operation, policy='create', config={'destination': ''}, destination='',
                   sources=list(map(str, sources)), selections=selections, reviewed_targets=targets)
    return execute_reviewed_image_batch(plan, expected_request=request, **callbacks)


class TransformTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.source = self.w.png('input/photo 雪.png')
        self.w.approve_overwrite()
        self.w.use_real_transform()
        self.w.use_headless_image_reviews()

    def pixels(self, path):
        result = subprocess.run([shutil.which('magick'), str(path), '-depth', '8', 'rgb:-'],
                                check=True, capture_output=True)
        data = result.stdout
        colors = ['ff0000', '00ff00', '0000ff', 'ffff00', 'ff00ff', '00ffff']
        return [colors.index(data[n:n+3].hex()) for n in range(0, len(data), 3)]

    def clean(self):
        self.assertFalse(list(self.w.root.rglob('.kimng-stage.*')))
        self.assertFalse(list(self.w.root.rglob('.kimng-publish.lock')))
        self.assertEqual(list((self.w.control / 'tmp').iterdir()), [])

    def test_real_clockwise_rotation_preserves_permissions_and_nanoseconds(self):
        # Rotate is strictly create-only: original permissions, timestamps, and
        # bytes are untouched while the derivative has the rotated pixels.
        self.source.chmod(0o640)
        os.utime(self.source, ns=(1600000000000000000, 1600000001123456789))
        before = self.w.observe(self.source)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = _rotated_output(self.source)
        self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2], result.stderr)
        self.assertEqual(self.w.observe(self.source), before)
        self.clean()

    def annotate(self, path, *tags):
        subprocess.run([shutil.which('exiftool'), '-overwrite_original', *tags, str(path)],
                       check=True, capture_output=True)

    def attach_icc(self):
        profile = self.w.path('.control/test.icc')
        profile.write_bytes(ICC_PROFILE)
        self.annotate(self.source, '-ICC_Profile<=' + str(profile))

    def test_lost_icc_profile_is_not_published(self):
        payload = self.source.read_bytes()
        self.attach_icc()
        before = self.w.observe(self.source)
        self.w.respond('magick', stdout='3 2\n', output_base64=base64.b64encode(payload).decode())
        result = self.w.python_action('kim_transform.py', 'flipflop', 'flip', '--', self.source)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))
        self.clean()

    def dimensions(self, path):
        return subprocess.run([shutil.which('identify'), '-format', '%m %w %h\n', str(path)],
                              check=True, capture_output=True, text=True).stdout.strip()

    def assert_failed_unchanged(self, result, before, expected='Failed: 1'):
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state, result.stderr)
        self.assertEqual(result.outputs, {})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c['tool'] == 'mogrify' for c in result.calls))
        self.clean()

    def fixture(self, relative, *options):
        output = self.w.path(relative)
        output.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([shutil.which('magick'), str(self.source), *options, str(output)],
                       check=True, capture_output=True)
        return output

    def test_real_exif_auto_orientation_and_wrapper(self):
        source = self.fixture('input/oriented.tiff')
        self.annotate(source, '-Orientation#=6', '-Artist=keep me')
        before = self.w.observe(source)
        result = self.w.python_action('kim_transform.py', 'rotatewithexif', '--', source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = _rotated_output(source, 'auto_rotated')
        self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2], result.stderr)
        self.assertEqual(self.dimensions(output), 'TIFF 2 3')
        tags = subprocess.run([shutil.which('exiftool'), '-s3', '-Orientation#', '-Artist', str(output)],
                              check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(tags, ['1'])
        self.assertEqual(self.w.observe(source), before)
        self.clean()

    def test_real_icc_and_metadata_retained(self):
        self.attach_icc()
        self.annotate(self.source, '-XMP:Title=private title', '-EXIF:Artist=fixture')
        before = self.w.observe(self.source)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = _rotated_output(self.source)
        profile = subprocess.run([shutil.which('exiftool'), '-b', '-ICC_Profile', str(output)],
                                 check=True, capture_output=True).stdout
        self.assertEqual(profile, ICC_PROFILE, result.stderr)
        tags = subprocess.run([shutil.which('exiftool'), '-s3', '-XMP:Title', '-Artist', str(output)],
                              check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertIn('private title', tags)
        self.assertIn('fixture', tags)
        self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2])
        self.assertEqual(self.w.observe(self.source), before)
        self.clean()

    def test_real_animated_gif_frames_timing_and_order(self):
        source = self.w.path('input/animated.gif')
        subprocess.run([shutil.which('magick'), '-delay', '7', str(self.source),
                        '-delay', '13', str(self.source), '-loop', '3', str(source)],
                       check=True, capture_output=True)
        before = self.w.observe(source)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = _rotated_output(source)
        metadata = subprocess.run([shutil.which('identify'), '-format', '%w %h %T\n', str(output)],
                                  check=True, capture_output=True, text=True).stdout
        self.assertEqual(self.w.observe(source), before)
        self.assertEqual(metadata, '2 3 7\n2 3 13\n', result.stderr)
        self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2] * 2)
        self.clean()

    def test_batch_spaces_unicode_and_parent_symlink(self):
        source2 = self.w.png('input/another image.png')
        parent = self.w.path('linked parent')
        parent.symlink_to(self.source.parent, target_is_directory=True)
        before = {p: self.w.observe(p) for p in (self.source, source2)}
        result = self.w.python_action('kim_transform.py', 'rotate', '180', '--', self.source, parent / source2.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        for source in (self.source, source2):
            self.assertEqual(self.pixels(_rotated_output(source)), [5, 4, 3, 2, 1, 0], result.stderr)
            self.assertEqual(self.w.observe(source), before[source])
        self.clean()

    def test_duplicate_selection_is_not_transformed_twice(self):
        before = self.w.observe(self.source)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source, self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(self.source), before)
        self.clean()

    def test_selected_symlink_and_hardlink_are_refused(self):
        alias = self.w.path('input/alias.png')
        alias.symlink_to(self.source.name)
        before = {p: self.w.observe(p) for p in (self.source, alias)}
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', alias)
        self.assert_failed_unchanged(result, before)
        alias.unlink()
        os.link(self.source, alias)
        before = {p: self.w.observe(p) for p in (self.source, alias)}
        result = self.w.python_action('kim_transform.py', 'flipflop', 'flop', '--', self.source, alias)
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state)
        self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
        self.clean()

    def test_preexisting_sibling_outputs_remain_untouched(self):
        occupied = self.w.png('input/photo 雪_rotated.png')
        dangling = self.w.path('input/photo 雪_flipped_vertical.png')
        dangling.symlink_to('absent')
        before = {p: self.w.observe(p) for p in (self.source, occupied, dangling)}
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.w.path('input/photo 雪_rotated_1.png')
        self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2], result.stderr)
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state)
        self.clean()

    def test_failure_of_metadata_preparation_preserves_source(self):
        before = self.w.observe(self.source)
        self.w.respond('touch', status=1)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))

    def test_failure_of_permissions_preserves_source(self):
        before = self.w.observe(self.source)
        self.w.respond('chmod', status=1)
        result = self.w.python_action('kim_transform.py', 'flipflop', 'flip', '--', self.source)
        self.assertEqual(self.w.observe(self.source), before)

    def test_failure_of_staging_preserves_source(self):
        before = self.w.observe(self.source)
        self.w.respond_to('mktemp', str(self.source.parent / '.kimng-stage.XXXXXX'), {'status': 1})
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assertEqual(self.w.observe(self.source), before)

    def test_failure_of_publication_preserves_source(self):
        before = self.w.observe(self.source)
        self.w.respond('ln', status=1)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertFalse(any(c['tool'] == 'cp' for c in result.calls))

    def test_unavailable_decoder_preserves_source(self):
        before = self.w.observe(self.source)
        self.w.respond('identify', status=127)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assert_failed_unchanged(result, {self.source: before})
        self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))

    def test_invalid_angle_and_mode_do_not_start_producer(self):
        before = self.w.observe(self.source)
        for args in (('rotate', 'abc'), ('rotate', '90 -strip'), ('flipflop', 'unknown')):
            result = self.w.python_action('kim_transform.py', *args, '--', self.source)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.w.observe(self.source), before)
            self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
            self.clean()


def real_transform_case(action, argument, pixels, dimensions):
    def test(self):
        os.utime(self.source, ns=(1600000000000000000, 1600000001123456789))
        before = self.w.observe(self.source)
        if action == 'rotate' and argument not in ('90', '180', '270', 'EXIF'):
            if float(argument) % 360 == 0:
                from kim_action_dialog import RotateBatchDialog
                self.assertEqual(RotateBatchDialog.selected_angle(None, {'mode': argument}), 'SKIP')
                self.assertFalse(_rotated_output(self.source).exists())
                output = self.source
            else:
                outcome = reviewed_transform([self.source], action, argument)
                self.assertEqual([item['ok'] for item in outcome], [True], outcome)
                output = _rotated_output(self.source)
            self.assertEqual(self.w.observe(self.source), before)
            self.assertEqual(self.pixels(output), pixels)
            self.assertEqual(self.dimensions(output), 'PNG ' + dimensions)
            self.clean()
            return
        result = self.w.python_action('kim_transform.py', action, argument, '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        if action == 'flipflop':
            tag = 'flipped_vertical' if argument.lstrip('-') == 'flip' else 'flopped_horizontal'
            output = _rotated_output(self.source, tag)
        else:
            output = _rotated_output(self.source)
        self.assertEqual(before.sha256, self.w.observe(self.source).sha256)
        self.assertEqual(self.pixels(output), pixels, result.stderr)
        self.assertEqual(self.dimensions(output), 'PNG ' + dimensions)
        self.assertFalse(any(c['tool'] == 'mogrify' for c in result.calls))
        self.clean()
    return test


for name, args in {
    '180': ('rotate', '180', [5, 4, 3, 2, 1, 0], '3 2'),
    '270': ('rotate', '270', [2, 5, 1, 4, 0, 3], '2 3'),
    'negative90': ('rotate', '-90', [2, 5, 1, 4, 0, 3], '2 3'),
    'signed360': ('rotate', '+360', [0, 1, 2, 3, 4, 5], '3 2'),
    'vertical': ('flipflop', 'flip', [3, 4, 5, 0, 1, 2], '3 2'),
    'horizontal': ('flipflop', 'flop', [2, 1, 0, 5, 4, 3], '3 2'),
    'dashed_flip': ('flipflop', '-flip', [3, 4, 5, 0, 1, 2], '3 2'),
}.items():
    setattr(TransformTests, 'test_real_' + name, real_transform_case(*args))


def producer_failure_case(kind):
    def test(self):
        before = self.w.observe(self.source)
        payload = self.source.read_bytes()
        response = {'stdout': '2 3\n'}
        if kind == 'nonzero':
            response['status'] = 1
        elif kind == 'partial':
            response.update(status=1, output_base64=base64.b64encode(payload[:35]).decode())
        elif kind == 'corrupt':
            response['output_base64'] = base64.b64encode(b'not an image').decode()
        elif kind == 'truncated':
            response['output_base64'] = base64.b64encode(payload[:55]).decode()
        elif kind == 'wrong_encoding':
            # Correct dimensions isolate the encoding check from geometry.
            wrong = self.fixture('.control/wrong.jpg', '-rotate', '90')
            response.update(stdout='2 3\n', output_base64=base64.b64encode(wrong.read_bytes()).decode())
        elif kind in ('wrong_dimensions', 'extra_frame', 'empty'):
            response['output_base64'] = base64.b64encode(b'' if kind == 'empty' else payload).decode()
            if kind == 'extra_frame':
                response['stdout'] = '3 2\n3 2\n'
        self.w.respond('magick', **response)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
        self.assert_failed_unchanged(result, {self.source: before})
        self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))
    return test


for kind in ('nonzero', 'partial', 'corrupt', 'truncated', 'wrong_encoding',
             'wrong_dimensions', 'extra_frame', 'empty'):
    setattr(TransformTests, 'test_producer_' + kind, producer_failure_case(kind))


def interruption_case(action, argument, phase, state):
    def test(self):
        second = self.w.png('input/next.png')
        before = {p: self.w.observe(p) for p in (self.source, second)}
        cancelled = phase == 'before'
        stages = {'input': 'Validating reviewed source', 'production': 'Encoding and verifying output',
                  'metadata': 'Publishing approved output'}

        def progress(index, total, source, label):
            nonlocal cancelled
            if label == stages.get(phase):
                cancelled = True

        outcome = reviewed_transform([self.source, second], action, argument,
                                     cancelled=lambda: cancelled, progress=progress)
        self.assertTrue(cancelled, (action, phase, state, outcome))
        if phase == 'before':
            self.assertEqual(outcome, [])
        else:
            self.assertEqual(len(outcome), 1, outcome)
            self.assertTrue(outcome[0].get('cancelled'), outcome)
        for path, orig in before.items():
            self.assertEqual(self.w.observe(path), orig)
        self.assertFalse(_rotated_output(self.source).exists())
        self.assertFalse(_rotated_output(second).exists())
        self.clean()
    return test


for action, argument, phase, state in (
    ('rotate', '90', 'before', 'cancelled'),
    ('rotate', 'EXIF', 'input', 'gone'),
    ('rotate', '-45.5', 'production', 'gone'),
    ('rotate', '90', 'metadata', 'cancelled'),
    ('flipflop', 'flip', 'before', 'gone'),
    ('flipflop', 'flop', 'input', 'cancelled'),
    ('flipflop', 'flip', 'production', 'query_failed'),
    ('flipflop', 'flop', 'metadata', 'owner_failed'),
    ('rotate', '90', 'metadata', 'malformed'),
):
    setattr(TransformTests, 'test_interruption_' + '_'.join((action, argument.replace('-', 'minus'), phase, state)),
            interruption_case(action, argument, phase, state))


def format_case(extension):
    def test(self):
        source = self.fixture('input/format.' + extension)
        before = self.w.observe(source)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = _rotated_output(source)
        self.assertTrue(output.is_file())
        self.assertEqual(self.w.observe(source), before)
        expected = {'jpg': 'JPEG', 'png': 'PNG', 'gif': 'GIF', 'tiff': 'TIFF',
                    'bmp': 'BMP', 'webp': 'WEBP', 'ppm': 'PPM', 'tga': 'TGA'}[extension]
        actual = self.dimensions(output)
        self.assertEqual(actual.split()[-2:], ['2', '3'])
        self.assertTrue(actual.startswith(expected), actual)
        self.clean()
    return test


for extension in ('jpg', 'png', 'gif', 'tiff', 'bmp', 'webp', 'ppm', 'tga'):
    setattr(TransformTests, 'test_real_format_' + extension, format_case(extension))


def angle_case(angle, dimensions):
    def test(self):
        before = self.w.observe(self.source)
        output = _rotated_output(self.source)
        if angle.endswith(('<', '>')):
            with self.assertRaisesRegex(ValueError, 'Invalid reviewed Rotate angle'):
                reviewed_transform([self.source], 'rotate', angle)
            self.assertFalse(output.exists())
        else:
            outcome = reviewed_transform([self.source], 'rotate', angle)
            self.assertEqual([item['ok'] for item in outcome], [True], outcome)
            self.assertEqual(self.dimensions(output), 'PNG ' + dimensions)
        self.assertEqual(self.w.observe(self.source), before)
        self.clean()
    return test


for name, angle, dimensions in (('45', '45', '5 6'), ('decimal', '12.5', '5 4'),
                                 ('negative_decimal', '-12.5', '5 4'),
                                 ('landscape_conditional', '90>', '2 3'),
                                 ('portrait_conditional_noop', '90<', '3 2')):
    setattr(TransformTests, 'test_real_custom_' + name, angle_case(angle, dimensions))


def unchanged_encoding_case(name):
    def test(self):
        source = self.w.path('input/' + name)
        source.write_bytes(self.source.read_bytes())
        before = self.w.observe(source)
        result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = _rotated_output(source)
        self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2], result.stderr)
        self.assertEqual(self.dimensions(output), 'PNG 2 3')
        self.assertEqual(self.w.observe(source), before)
        self.clean()
    return test


for name in ('extensionless', 'misleading.jpg'):
    setattr(TransformTests, 'test_real_encoding_' + name.replace('.', '_'), unchanged_encoding_case(name))


def test_consistent_but_wrong_right_angle_dimensions_are_rejected(self):
    before = self.w.observe(self.source)
    self.w.respond('magick', stdout='3 2\n',
                   output_base64=base64.b64encode(self.source.read_bytes()).decode())
    result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', self.source)
    self.assert_failed_unchanged(result, {self.source: before})
    self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))


TransformTests.test_consistent_but_wrong_right_angle_dimensions_are_rejected = test_consistent_but_wrong_right_angle_dimensions_are_rejected


def exif_orientation_case(orientation, pixels, dimensions):
    def test(self):
        source = self.fixture('input/exif.tiff')
        self.annotate(source, '-Orientation#=' + str(orientation))
        before = self.w.observe(source)
        result = self.w.python_action('kim_transform.py', 'rotate', '--exif', '--', source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.w.observe(source), before)
        output = _rotated_output(source, 'auto_rotated')
        target = output if output.is_file() else source
        self.assertEqual(self.pixels(target), pixels, result.stderr)
        self.assertEqual(self.dimensions(target), 'TIFF ' + dimensions)
        self.clean()
    return test


for orientation, pixels, dimensions in (
    (1, [0, 1, 2, 3, 4, 5], '3 2'),
    (2, [2, 1, 0, 5, 4, 3], '3 2'),
    (3, [5, 4, 3, 2, 1, 0], '3 2'),
    (4, [3, 4, 5, 0, 1, 2], '3 2'),
    (5, [0, 3, 1, 4, 2, 5], '2 3'),
    (7, [5, 2, 4, 1, 3, 0], '2 3'),
    (8, [2, 5, 1, 4, 0, 3], '2 3'),
):
    setattr(TransformTests, 'test_real_exif_orientation_' + str(orientation),
            exif_orientation_case(orientation, pixels, dimensions))


def test_real_optimized_gif_preserves_composited_pixels(self):
    second = self.fixture('input/second.png', '-fill', 'red', '-draw', 'point 2,1')
    source = self.w.path('input/optimized.gif')
    subprocess.run([shutil.which('magick'), '-delay', '7', str(self.source),
                    '-delay', '13', str(second), '-layers', 'Optimize', str(source)],
                   check=True, capture_output=True)
    before = self.w.observe(source)
    result = self.w.python_action('kim_transform.py', 'rotate', '90', '--', source)
    self.assertEqual(result.returncode, 0, result.stderr)
    output = _rotated_output(source)
    actual = subprocess.run([shutil.which('magick'), str(output), '-coalesce', '-depth', '8', 'rgb:-'],
                            check=True, capture_output=True).stdout
    colors = [bytes.fromhex(x) for x in ('ff0000', '00ff00', '0000ff', 'ffff00', 'ff00ff', '00ffff')]
    expected = b''.join(colors[i] for i in [3, 0, 4, 1, 5, 2, 3, 0, 4, 1, 0, 2])
    self.assertEqual(actual, expected, result.stderr)
    self.assertEqual(self.w.observe(source), before)
    self.clean()


TransformTests.test_real_optimized_gif_preserves_composited_pixels = test_real_optimized_gif_preserves_composited_pixels


def test_interruption_between_items_keeps_completed_replacement(self):
    second = self.w.png('input/second.png')
    before_first = self.w.observe(self.source)
    before_second = self.w.observe(second)
    completed = []
    outcome = reviewed_transform(
        [self.source, second], 'rotate', '90',
        item_finished=completed.append, cancelled=lambda: bool(completed),
    )
    self.assertEqual(outcome, completed)
    self.assertEqual([item['ok'] for item in outcome], [True], outcome)
    self.assertEqual(self.pixels(_rotated_output(self.source)), [3, 0, 4, 1, 5, 2])
    self.assertEqual(self.w.observe(self.source), before_first)
    self.assertEqual(self.w.observe(second), before_second)
    self.assertFalse(_rotated_output(second).exists())
    self.clean()


TransformTests.test_interruption_between_items_keeps_completed_replacement = test_interruption_between_items_keeps_completed_replacement


def test_missing_decoded_frame_preserves_original(self):
    source = self.w.path('input/two.gif')
    subprocess.run([shutil.which('magick'), str(self.source), str(self.source), str(source)],
                   check=True, capture_output=True)
    one = self.fixture('.control/one.gif')
    before = self.w.observe(source)
    self.w.respond('magick', stdout='3 2\n3 2\n', output_base64=base64.b64encode(one.read_bytes()).decode())
    result = self.w.python_action('kim_transform.py', 'rotate', '180', '--', source)
    self.assert_failed_unchanged(result, {source: before})
    self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))


TransformTests.test_missing_decoded_frame_preserves_original = test_missing_decoded_frame_preserves_original


def test_extra_decoded_frame_preserves_original(self):
    source = self.fixture('input/one.gif')
    payload = self.w.path('.control/two.gif')
    subprocess.run([shutil.which('magick'), str(source), str(source), str(payload)],
                   check=True, capture_output=True)
    before = self.w.observe(source)
    self.w.respond('magick', stdout='3 2\n', output_base64=base64.b64encode(payload.read_bytes()).decode())
    result = self.w.python_action('kim_transform.py', 'rotate', '180', '--', source)
    self.assert_failed_unchanged(result, {source: before})
    self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))


TransformTests.test_extra_decoded_frame_preserves_original = test_extra_decoded_frame_preserves_original
