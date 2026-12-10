"""Read-only PSD boundary shared by Recipes and scoped ImageMagick consumers.

Scene zero invokes the PSD coder's merged-image / conditional layer fallback.
Never flatten an image list ourselves. TIFF staging retains 16-bit samples and
alpha. Destination encoders retain their existing precision rules (for example,
JPEG/GIF quantize to 8-bit; PNG/TIFF can retain 16-bit). Recipes retain RGB ICC until their ordered color step. Shell image
consumers normalize RGB to sRGB too; profiled CMYK/gray is transformed before
consumers that assume RGB. Untagged CMYK and unsupported modes fail closed.
"""
import contextlib
import contextvars
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile

from kim_image_encoding import find_srgb_profile
import kim_process as process
from kim_process import ProcessError as PSDError

WARNING = ('PSD compatibility: KIMng uses the saved composite or ImageMagick’s best-effort '
           'reconstruction. Masks, blend modes, adjustment layers, text and effects may look different. '
           'Composite provenance cannot be reliably detected.')
LIMITS = ['-limit', 'memory', '256MiB', '-limit', 'map', '512MiB',
          '-limit', 'disk', '1GiB', '-limit', 'thread', '2', '-limit', 'time', '120']


def command(args, **kwargs):
    try:
        result = process.run_process(args, timeout=150, **kwargs)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PSDError('PSD processing failed: ' + str(exc)) from exc
    diagnostics = process.metadata_diagnostics(args, result.returncode, result.stderr.decode(errors='replace'))
    if result.returncode or diagnostics:
        raise PSDError('PSD processing failed: ' + result.stderr.decode(errors='replace').strip())
    return result.stdout


def _protected_regular(fd):
    return (stat.S_ISREG(os.fstat(fd).st_mode)
            and bool(fcntl.fcntl(fd, fcntl.F_GETFL) & getattr(os, 'O_NOATIME', 0)))


def protected_header(path):
    fd = process.open_inspection_fd(path)
    try:
        return parse_header(os.pread(fd, 26, 0))
    finally:
        os.close(fd)


# Existing advisory and library callers use the historical spelling.
header = protected_header


def parse_header(data):
    if not data.startswith(b'8BPS'):
        return None
    if len(data) != 26:
        raise PSDError('Truncated PSD header')
    version, = struct.unpack('>H', data[4:6])
    if version != 1:
        raise PSDError('PSB / large Photoshop documents are not supported')
    height, width, depth, mode = struct.unpack('>IIHH', data[14:26])
    if not width or not height or width > 30000 or height > 30000 or width * height > 256_000_000:
        raise PSDError('PSD canvas exceeds the 256 megapixel / 30000 pixel safety limit')
    if depth not in (8, 16) or mode not in (1, 3, 4):
        raise PSDError('PSD requires 8/16-bit RGB, grayscale or profiled CMYK')
    return width, height, depth, mode


def srgb():
    profile = find_srgb_profile()
    if profile is not None:
        return profile
    raise PSDError('An installed sRGB ICC profile is required for PSD color interpretation')


def normalize(path, directory, rgb=False, *, source_fd=None):
    """Return one verified TIFF, or the original path for non-PSD inputs."""
    if source_fd is None:
        fd = process.open_inspection_fd(path)
        try:
            document = parse_header(os.pread(fd, 26, 0))
            if document is None:
                return str(path)
            return _stage_composite(path, directory, rgb, fd, document)
        finally:
            os.close(fd)
    if not _protected_regular(source_fd):
        raise PSDError('Protected PSD input is required')
    document = parse_header(os.pread(source_fd, 26, 0))
    if document is None:
        raise PSDError('PSD changed during protected inspection')
    return _stage_composite(path, directory, rgb, source_fd, document)


def _stage_composite(path, directory, rgb, source_fd, document):
    width, height, depth, mode = document
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    source_stat = os.fstat(source_fd)
    identity = (source_stat.st_dev, source_stat.st_ino, source_stat.st_size,
                source_stat.st_mtime_ns, source_stat.st_ctime_ns)
    target = directory / (hashlib.sha256(repr((identity, rgb)).encode()).hexdigest() + '.tiff')
    def check_source():
        current = os.lstat(path)
        if identity != (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns):
            raise PSDError('PSD changed during inspection; retry with a stable source')

    if target.is_file():
        check_source()
        return str(target)
    if sum(p.stat().st_size for p in directory.glob('*.tiff')) > 2 * 1024**3:
        raise PSDError('PSD staging exceeds the 2 GiB batch limit; use a smaller batch')
    process.stage('Reading Photoshop document')
    fd, temporary = tempfile.mkstemp(suffix='.tiff', dir=directory)
    os.close(fd)
    try:
        # Inspect the document profile too: a decoder may discard a damaged
        # resource, which must not turn a malformed ICC into an sRGB assumption.
        process.stage('Inspecting Photoshop color profile')
        def source_command(args):
            os.lseek(source_fd, 0, os.SEEK_SET)
            return command(args, stdin=source_fd)

        source_command(['exiftool', '-s3', '-ICC_Profile:ProfileFileSignature', '-'])
        # Decode real pixels, not a ping: a plausible header is insufficient.
        process.stage('Preparing Photoshop composite')
        decode = ['magick', *LIMITS, '-regard-warnings', 'psd:-[0]',
                  '+repage', '-compress', 'Zip', 'TIFF:' + temporary]
        source_command(decode)
        from kim_image_encoding import inspect_image_source
        from kim_process import source_token

        composite_path = Path(temporary)

        observation = inspect_image_source(
            composite_path,
            source_token(composite_path.lstat()),
            fields='%w|%h|%z|%[colorspace]\n',
            full_decode=True,
            regard_warnings=False,
            timeout=180,
        )

        if observation.returncode or observation.stderr:
            raise PSDError(
                "Cannot verify Photoshop composite: "
                + observation.stderr.decode(
                    "utf-8", errors="replace"
                ).strip()
            )

        record = observation.stdout.decode().splitlines()
        if len(record) != 1:
            raise PSDError('PSD did not produce exactly one composite')
        w, h, bits, colorspace = record[0].split('|')
        if (int(w), int(h)) != (width, height):
            raise PSDError('PSD composite does not match the document canvas')
        process.stage('Inspecting composite color profile')
        has_icc = bool(command(['exiftool', '-b', '-ICC_Profile', temporary]))
        if mode == 4 and not has_icc:
            raise PSDError('Unprofiled CMYK PSD has unknown source colors; assign a valid source ICC profile before exporting')
        color_args = []
        if has_icc and (rgb or mode in (1, 4) or colorspace.lower() not in ('srgb', 'rgb')):
            color_args = ['-profile', srgb()]
        elif not has_icc:
            warning = 'Unprofiled RGB/grayscale source: KIMng assumed sRGB for color interpretation.'
            process.add_warning(warning)
            if mode == 1: color_args += ['-colorspace', 'sRGB']
            color_args += ['-profile', srgb()]
        if color_args:
            process.stage('Converting composite color profile')
            converted = temporary + '.color.tiff'
            try:
                command(['magick', *LIMITS, '-regard-warnings', temporary, *color_args,
                         '-depth', str(depth), '-compress', 'Zip', 'TIFF:' + converted])
                os.replace(converted, temporary)
            finally:
                if os.path.exists(converted): os.unlink(converted)
        # IM serializes IPTC while decoding and can thereby invalidate a valid
        # Photoshop digest. Restore the source blocks verbatim, not individual
        # tags, without copying the source CMYK ICC onto transformed RGB pixels.
        # A digest already stale in the original remains stale: never repair it.
        process.stage('Preserving Photoshop metadata')
        blocks = {}
        for tag in ('IPTC','XMP'):
            blocks[tag] = source_command(['exiftool','-b','-' + tag,'-'])
        if any(blocks.values()):
            source_command(['exiftool','-overwrite_original','-TagsFromFile','-','-IPTC','-XMP',temporary])
            for tag, payload in blocks.items():
                actual = command(['exiftool','-b','-' + tag,temporary])
                # TIFF's IPTC tag uses four-byte LONG values. ExifTool pads
                # only that block to a word boundary; XMP must match exactly.
                padded = payload + b'\0' * (-len(payload) % 4) if tag == 'IPTC' else payload
                if actual not in (payload,padded):
                    raise PSDError('PSD ' + tag + ' block could not be preserved verbatim; no output was published')
        process.stage('Validating Photoshop composite')
        validation = ['-profile', srgb()] if has_icc and not color_args else []
        command(['magick', *LIMITS, '-regard-warnings', temporary, *validation, 'null:'])
        check_source()
        if sum(p.stat().st_size for p in directory.glob('*.tiff') if str(p) != temporary) + os.path.getsize(temporary) > 2 * 1024**3:
            raise PSDError('PSD staging exceeds the 2 GiB batch limit; use a smaller batch')
        os.replace(temporary, target)
        process.record_warnings(directory,path,identity,[WARNING]+process.session_warnings())
        return str(target)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


_SESSION = contextvars.ContextVar('kim_psd_session', default=None)


@contextlib.contextmanager
def source_session():
    """Bound reuse to one source inspection/execution, never a persistent cache.

    ContextVars isolate Qt workers. Each entry still checks the source identity
    and color policy; a new batch/settings generation gets a fresh workspace.
    """
    if _SESSION.get() is not None:
        yield
        return
    with tempfile.TemporaryDirectory(prefix='kim-psd-') as directory:
        token = _SESSION.set(directory)
        try:
            with process.warning_context():
                yield
        finally:
            _SESSION.reset(token)


@contextlib.contextmanager
def prepared_read(args, path, fd=None):
    """Resolve the designated stdin source to protected stdin or the session's PSD composite."""
    with contextlib.ExitStack() as stack:
        if fd is None:
            fd = process.open_inspection_fd(path)
            stack.callback(os.close, fd)
        elif not _protected_regular(fd):
            raise PSDError('Protected image input is required')
        pixels = args[0] in ('magick', 'identify')
        profile = any(arg.startswith('-ICC_Profile') for arg in args)
        document = parse_header(os.pread(fd, 26, 0)) if pixels or profile else None
        if document is not None:
            stack.enter_context(source_session())
            composite = _stage_composite(path, _SESSION.get(), False, fd, document)
            args = list(args)
            index = next(i for i, arg in enumerate(args) if arg == '-' or arg.endswith(':fd:0'))
            args[index] = composite
            yield args, None
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            yield args, fd


@contextlib.contextmanager
def prepared(args, directory=None, rgb=False):
    """Normalize input arguments; output names and metadata writes stay untouched."""
    with contextlib.ExitStack() as stack:
        if directory is None:
            directory = _SESSION.get()
        if directory is None:
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix='kim-psd-'))
        result = list(args)
        # Only ImageMagick reads and ICC inspection use staged pixels/profile.
        icc_read = (args[0] == 'exiftool' and any(a.startswith('-ICC_Profile') for a in args)
                    and not any('=' in a or a == '-TagsFromFile' for a in args))
        identify = args[0] == 'identify' or args[:2] == ['magick', 'identify']
        if identify or icc_read:
            # The dispatcher's identify and read-only ICC calls end in the input.
            inputs = range(len(args) - 1, len(args))
        elif args[0] == 'magick':
            # Dispatcher image lists start the command or follow -- (montage).
            # Stop before options and exclude the encoder's final output operand.
            first = args.index('--') + 1 if '--' in args else 1
            inputs = range(first, len(args) - 1)
        else:
            inputs = ()
        first_image = inputs.start if inputs else -1
        for index in inputs:
            candidate = args[index]
            if candidate == '-' or candidate.startswith(('-', '+')) and index > first_image:
                break
            selector = ''
            if not os.path.isfile(candidate) and candidate.endswith('[0]'):
                candidate, selector = candidate[:-3], '[0]'
            if not os.path.isfile(candidate):
                break
            fd = process.open_inspection_fd(candidate)
            try:
                document = parse_header(os.pread(fd, 26, 0))
                if document is not None:
                    result[index] = _stage_composite(candidate, directory, rgb, fd, document) + selector
            finally:
                os.close(fd)
        yield result


def opaque_background(args):
    if not args or args[0] != 'magick': return args
    output = args[-1]
    coder = output.split(':', 1)[0].lower() if ':' in output else Path(output).suffix[1:].lower()
    if coder in ('jpg', 'jpeg', 'jpe', 'jfif', 'bmp', 'pdf', 'ppm'):
        return args[:-1] + ['-background', 'white', '-alpha', 'remove', '-alpha', 'off', output]
    return args


def main():
    args = sys.argv[1:]
    directory = os.environ.get('KIM_PSD_CACHE')
    process._WARNINGS.set([])
    # Shell publication monitors already own this entire group. Decoder
    # children must remain in it so cancelling the wrapper stops staging too.
    # Qt/library callers instead own a private group for each tool invocation.
    process._SHELL_GROUP.set(True)
    if not directory:
        raise PSDError('PSD staging workspace is unavailable')
    # Shell consumers sometimes read from stdin, including the monitored
    # slideshow encoder. Preserve their stdin convention and process group.
    replacement = None
    if (any(arg == '-' or arg.startswith('-[') or arg.endswith((':-', ':fd:0')) for arg in args[1:])
            and stat.S_ISREG(os.fstat(0).st_mode)):
        source = os.readlink('/proc/self/fd/0')
        if not _protected_regular(0):
            # Legacy shell redirections supply an ordinary open description.
            # Pin the same regular inode before even inspecting the signature.
            fd = process.open_inspection_fd(source)
            try:
                if not os.path.samestat(os.fstat(0), os.fstat(fd)):
                    raise PSDError('Standard input changed before inspection')
                os.lseek(fd, os.lseek(0, 0, os.SEEK_CUR), os.SEEK_SET)
                os.dup2(fd, 0)
            finally:
                os.close(fd)
        document = parse_header(os.pread(0, 26, 0))
        if document is not None:
            replacement = _stage_composite(source, directory, True, 0, document)
    with prepared(args, directory, rgb=True) as resolved:
        if replacement or resolved != args:
            resolved = opaque_background(resolved)
        if replacement:
            with open(replacement, 'rb') as stream:
                os.dup2(stream.fileno(), 0)
        process.stage('Reading metadata' if resolved[0]=='exiftool' else 'Inspecting image' if resolved[0]=='identify' or resolved[1:2]==['identify'] else 'Processing image')
        os.execvp(resolved[0], resolved)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (PSDError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        cache = os.environ.get('KIM_PSD_CACHE')
        if cache:
            Path(cache).mkdir(mode=0o700, parents=True, exist_ok=True)
            with open(Path(cache) / 'errors.txt', 'a') as log:
                log.write(str(exc) + '\n')
            if os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
                try:
                    subprocess.run(['kdialog', '--title', 'KIMng - PSD source', '--passivepopup', str(exc), '12'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        sys.exit(1)
