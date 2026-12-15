"""Invocation-private compression artifacts and verified staging.

This module is intentionally independent of Qt and GUI preview code.
Artifact retention is not authorization to publish.
"""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

from kim_image_encoding import encoder_definition, jpeg_options
from kim_process import checkpoint, open_inspection_fd, source_token, check_source

MAX_ARTIFACT_CACHE = 256 * 1024**2



@dataclass(frozen=True)
class CompressionOptions:
    jpeg_quality: int
    webp_quality: int
    avif_quality: int
    png_level: int
    jpeg_scan: str
    jpeg_optimize: bool
    webp_mode: str = 'auto'
    jxl_mode: str = 'auto'
    jxl_quality: int = 90
    jxl_effort: int = 3

    def __post_init__(self):
        self.settings('WEBP')
        self.settings('JXL')

    def settings(self, coder):
        from kim_image_encoding import still_encoder_settings
        return still_encoder_settings(coder, vars(self),
                                      self.webp_quality if coder == 'WEBP' else self.jxl_quality)

    def encoder_args(self):
        if self.webp_mode == self.jxl_mode == 'auto':
            return []
        return [self.webp_mode, self.jxl_mode, str(self.jxl_quality), str(self.jxl_effort)]


    @classmethod
    def from_args(cls, jpeg, webp, avif, png, scan, optimize,
                  webp_mode='auto', jxl_mode='auto', jxl_quality='90', jxl_effort='3'):
        values = tuple(int(value) for value in (jpeg, webp, avif, png))
        if (not all(1 <= value <= 100 for value in values[:3]) or not 0 <= values[3] <= 9
                or scan not in ('', 'Plane', 'None') or optimize not in ('true', 'false')):
            raise ValueError('Invalid compression preview settings')
        return cls(*values, scan, optimize == 'true', webp_mode, jxl_mode, int(jxl_quality), int(jxl_effort))

    def encoding_key(self, coder):
        """Return only settings affecting this format's output."""
        coder = coder.upper()

        if coder == 'JPEG':
            return (
                coder,
                self.jpeg_quality,
                self.jpeg_scan,
                self.jpeg_optimize,
            )

        if coder == 'PNG':
            return (coder, self.png_level)

        if coder == 'WEBP':
            return (coder, self.webp_quality) if self.webp_mode == 'auto' else (coder, *self.settings(coder))
        if coder == 'JXL':
            return (coder, *self.settings(coder))

        if coder == 'AVIF':
            return (coder, self.avif_quality)

        raise ValueError(
            f'Unsupported compression format: {coder}'
        )

    def description(self, coder):
        if coder == 'WEBP':
            if self.webp_mode == 'lossless':
                return 'WebP lossless'
            if self.webp_mode == 'auto' and self.webp_quality == 100:
                return 'WebP automatic, quality 100'
            return f'WebP lossy quality: {self.webp_quality}'
        if coder == 'JXL':
            from kim_image_encoding import JXL_DEFAULT_EFFORT
            mode, quality, effort = self.settings(coder)
            label = 'lossy quality ' + quality if quality else 'lossless'
            return f'JPEG XL {label}, effort {effort or JXL_DEFAULT_EFFORT}'
        return ''

    def flags(self, coder):
        if coder == 'JPEG':
            return jpeg_options(self.jpeg_scan, optimize=self.jpeg_optimize,
                                quality=self.jpeg_quality)
        if coder == 'PNG':
            return encoder_definition('png-compression', self.png_level)
        if coder == 'WEBP':
            from kim_image_encoding import webp_quality_options
            return webp_quality_options(self.webp_mode, self.webp_quality)
        if coder == 'AVIF':
            return ['-quality', str(self.avif_quality)]
        raise ValueError('This format requires a dedicated encoder')




def artifact_key(source, expected, options, coder):
    """Identify encoded bytes independently of unrelated settings."""
    return hashlib.sha256(os.fsencode(repr((
        'compression-artifact-v2',
        str(Path(source).absolute()),
        tuple(expected),
        options.encoding_key(coder),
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
        self._used_bytes = self.usage()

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

    def retain(self, source, expected, options, encoded, *, coder):
        checkpoint()
        check_source(source, expected)

        encoded = Path(encoded)
        key = artifact_key(source, expected, options, coder)
        target = self.directory / key

        if target.exists() or target.is_symlink():
            return False

        length, checksum = _artifact_digest(encoded)

        if length <= 0:
            return False

        manifest = json.dumps({
            'version': 2,
            'key': key,
            'length': length,
            'sha256': checksum,
        }, sort_keys=True).encode('ascii')

        required = length + len(manifest)

        if self._used_bytes + required > MAX_ARTIFACT_CACHE:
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
            self._used_bytes += required

            return True

        finally:
            if temporary.exists():
                shutil.rmtree(temporary)


    def stage(self, source, expected, options, destination, *, coder):
        """Copy a qualified artifact into an owned staging file.

        False means no artifact exists. Invalid artifacts raise.
        This operation never publishes an image.
        """
        checkpoint()

        source = Path(source)
        destination = Path(destination)

        check_source(source, expected)
        _private_directory(self.directory)

        key = artifact_key(source, expected, options, coder)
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
            manifest.get('version') != 2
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
