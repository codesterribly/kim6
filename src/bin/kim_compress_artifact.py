"""Invocation-private compression artifacts and verified staging.

This module is intentionally independent of Qt and GUI preview code.
Artifact retention is not authorization to publish.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

from kim_image_encoding import encoder_definition, jpeg_options
from kim_process import checkpoint, open_inspection_fd

MAX_ARTIFACT_CACHE = 256 * 1024**2

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

_STAMP = re.compile(r'(\d+):(\d+):(\d+):(\d+):(.+ [+-]\d{4}):(.+ [+-]\d{4})')

@dataclass(frozen=True)
class CompressionOptions:
    jpeg_quality: int
    webp_quality: int
    avif_quality: int
    png_level: int
    jpeg_scan: str
    jpeg_optimize: bool

    @classmethod
    def from_args(cls, jpeg, webp, avif, png, scan, optimize):
        values = tuple(int(value) for value in (jpeg, webp, avif, png))
        if (not all(1 <= value <= 100 for value in values[:3]) or not 0 <= values[3] <= 9
                or scan not in ('Plane', 'None') or optimize not in ('true', 'false')):
            raise ValueError('Invalid compression preview settings')
        return cls(*values, scan, optimize == 'true')

    def flags(self, coder):
        if coder == 'JPEG':
            return jpeg_options(self.jpeg_scan, optimize=self.jpeg_optimize,
                                quality=self.jpeg_quality)
        if coder == 'PNG':
            return encoder_definition('png-compression', self.png_level)
        return ['-quality', str(self.webp_quality if coder == 'WEBP' else self.avif_quality)]

def source_token(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Compression preview needs an independent regular source file')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

def planned_token(stamp):
    """Read the existing GNU stat review stamp without truncating nanoseconds."""
    match = _STAMP.fullmatch(stamp)
    if not match or match[1] != '1':
        raise ValueError('Compression review did not capture a regular source identity')

    def timestamp(value):
        first, fraction = value.split('.', 1)
        nanos, offset = fraction.split()
        if len(nanos) != 9 or not nanos.isdecimal():
            raise ValueError('Invalid timestamp in compression review')
        delta = datetime.fromisoformat(first + offset) - _EPOCH
        return (delta.days * 86400 + delta.seconds) * 10**9 + int(nanos)

    return (*map(int, match.groups()[1:4]), timestamp(match[5]), timestamp(match[6]))

def check_source(source, expected):
    if source_token(source.lstat()) != expected:
        raise ValueError('Source changed since compression was planned')

def artifact_key(source, expected, options):
    return hashlib.sha256(os.fsencode(repr((
        str(source), expected, options,
    )))).hexdigest()

def _private_directory(path):
    info = path.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError(
            'Compression artifact directory is not private'
        )

def _artifact_digest(path):
    with os.fdopen(
        open_inspection_fd(path), 'rb'
    ) as stream:
        before = source_token(os.fstat(stream.fileno()))
        checksum = hashlib.sha256()
        length = 0

        while True:
            checkpoint()
            block = stream.read(1024 * 1024)
            if not block:
                break
            checksum.update(block)
            length += len(block)

        if source_token(os.fstat(stream.fileno())) != before:
            raise ValueError('Compression artifact changed')

        check_source(path, before)

        if length != before[2]:
            raise ValueError('Incomplete compression artifact')

        return length, checksum.hexdigest()

class ArtifactCache:
    """Optional invocation-private encoded artifacts.

    Retention is not authorization to publish an output.
    """

    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        _private_directory(self.directory)

    def usage(self):
        total = 0

        for entry in self.directory.iterdir():
            _private_directory(entry)

            for child in entry.iterdir():
                info = child.lstat()

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                ):
                    raise ValueError(
                        'Unexpected compression artifact entry'
                    )

                total += info.st_size

        return total

    def retain(self, source, expected, options, encoded):
        checkpoint()
        check_source(source, expected)

        encoded = Path(encoded)
        key = artifact_key(source, expected, options)
        target = self.directory / key

        if target.exists() or target.is_symlink():
            return False

        length, checksum = _artifact_digest(encoded)

        if length <= 0:
            return False

        manifest = json.dumps({
            'version': 1,
            'key': key,
            'length': length,
            'sha256': checksum,
        }, sort_keys=True).encode('ascii')

        required = length + len(manifest)

        if self.usage() + required > MAX_ARTIFACT_CACHE:
            return False

        if shutil.disk_usage(self.directory).free < required:
            return False

        temporary = Path(tempfile.mkdtemp(
            prefix='retain-', dir=self.directory
        ))

        try:
            # The encoder output is already private.
            # Move it without creating another full copy.
            os.replace(encoded, temporary / 'encoded')

            (temporary / 'manifest.json').write_bytes(
                manifest
            )

            checkpoint()
            check_source(source, expected)

            os.rename(temporary, target)

            return True

        finally:
            if temporary.exists():
                shutil.rmtree(temporary)


    def stage(self, source, expected, options, destination):
        """Copy a qualified artifact into an owned staging file.

        False means no artifact exists. Invalid artifacts raise.
        This operation never publishes an image.
        """
        checkpoint()

        source = Path(source)
        destination = Path(destination)

        check_source(source, expected)
        _private_directory(self.directory)

        key = artifact_key(source, expected, options)
        entry = self.directory / key

        try:
            entry.lstat()
        except FileNotFoundError:
            return False

        _private_directory(entry)

        manifest_path = entry / 'manifest.json'
        artifact = entry / 'encoded'

        with os.fdopen(
            open_inspection_fd(manifest_path), 'rb'
        ) as stream:
            info = os.fstat(stream.fileno())
            manifest_token = source_token(info)

            if info.st_size > 4096:
                raise ValueError('Oversized artifact manifest')

            manifest = json.loads(stream.read(4097))

            if source_token(
                os.fstat(stream.fileno())
            ) != manifest_token:
                raise ValueError('Artifact manifest changed')

            check_source(manifest_path, manifest_token)

        if not isinstance(manifest, dict):
            raise ValueError('Invalid artifact manifest')

        length = manifest.get('length')
        checksum = manifest.get('sha256')

        if (
            manifest.get('version') != 1
            or manifest.get('key') != key
            or type(length) is not int
            or not 0 < length <= MAX_ARTIFACT_CACHE
            or not isinstance(checksum, str)
            or not re.fullmatch('[0-9a-f]{64}', checksum)
        ):
            raise ValueError('Invalid compression artifact manifest')

        _private_directory(destination.parent)

        created = False

        try:
            with os.fdopen(
                open_inspection_fd(artifact), 'rb'
            ) as input_stream:

                token = source_token(
                    os.fstat(input_stream.fileno())
                )

                if token[2] != length:
                    raise ValueError('Artifact length mismatch')

                fd = os.open(
                    destination,
                    os.O_WRONLY | os.O_CREAT |
                    os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                )
                created = True

                digest = hashlib.sha256()
                copied = 0

                with os.fdopen(fd, 'wb') as output_stream:
                    while True:
                        checkpoint()
                        block = input_stream.read(1024 * 1024)

                        if not block:
                            break

                        copied += len(block)

                        if copied > length:
                            raise ValueError(
                                'Artifact exceeded expected length'
                            )

                        digest.update(block)
                        output_stream.write(block)

                if copied != length:
                    raise ValueError('Incomplete artifact copy')

                if digest.hexdigest() != checksum:
                    raise ValueError('Artifact checksum mismatch')

                if source_token(
                    os.fstat(input_stream.fileno())
                ) != token:
                    raise ValueError('Artifact changed during copy')

                check_source(artifact, token)
                check_source(manifest_path, manifest_token)

            checkpoint()
            check_source(source, expected)

        except BaseException:
            if created:
                destination.unlink(missing_ok=True)
            raise

        return True

def main():
    # Exit 0: verified artifact staged.
    # Exit 3: artifact unavailable; normal encode permitted.
    # Exit 1: invalid artifact or staging failure.
    if len(sys.argv) != 12 or sys.argv[1] != 'stage-artifact':
        return 2

    directory, source, stamp, destination = sys.argv[2:6]

    try:
        options = CompressionOptions.from_args(*sys.argv[6:])
        expected = planned_token(stamp)

        check_source(Path(source), expected)

        directory = Path(directory)

        try:
            directory.lstat()
        except FileNotFoundError:
            return 3

        cache = ArtifactCache(directory)

        return 0 if cache.stage(
            source, expected, options, destination
        ) else 3

    except (OSError, ValueError) as error:
        print(
            'Compression artifact rejected: ' + str(error),
            file=sys.stderr,
        )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
