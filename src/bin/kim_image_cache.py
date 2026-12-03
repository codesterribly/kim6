"""Bounded invocation-private original-image cache."""

from collections import OrderedDict
from pathlib import Path
from threading import Event, RLock

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColorSpace, QImage

from kim_photo_selection import read_thumbnail
from kim_process import check_source, checkpoint


class OriginalImageCache:
    """Reuse protected source decodes across native image workflows.

    Entries are independent of operation, encoder settings and
    destination. A cached image never authorizes publication.
    """

    def __init__(
        self,
        maximum_bytes=64 * 1024**2,
        maximum_size=None,
    ):
        self.maximum_bytes = int(maximum_bytes)
        self.maximum_size = QSize(
            maximum_size if maximum_size is not None
            else QSize(640, 420)
        )

        if self.maximum_bytes <= 0:
            raise ValueError("Invalid image cache budget")

        self._entries = OrderedDict()
        self._used_bytes = 0
        self._lock = RLock()
        self._inflight = {}

        self.hits = 0
        self.misses = 0
        self.evictions = 0

    @property
    def used_bytes(self):
        with self._lock:
            return self._used_bytes

    def _key(self, source, expected):
        return str(Path(source).absolute()), tuple(expected)

    def peek(self, source, expected):
        """Return an existing image without performing a decode."""
        checkpoint()

        source = Path(source)
        expected = tuple(expected)
        check_source(source, expected)

        key = self._key(source, expected)

        with self._lock:
            image = self._entries.get(key)

            if image is None:
                return None

            self._entries.move_to_end(key)
            self.hits += 1

            result = QImage(image)

        check_source(source, expected)
        return result

    def get(self, source, expected):
        """Coordinate identical protected source decodes."""
        source = Path(source)
        expected = tuple(expected)
        key = self._key(source, expected)

        while True:
            checkpoint()

            cached = self.peek(source, expected)

            if cached is not None:
                return cached

            with self._lock:
                event = self._inflight.get(key)

                if event is None:
                    event = Event()
                    self._inflight[key] = event
                    owner = True
                else:
                    owner = False

            if owner:
                try:
                    return self._decode(source, expected)
                finally:
                    with self._lock:
                        self._inflight.pop(key, None)
                        event.set()

            while not event.wait(0.025):
                checkpoint()

    def decoding(self, source, expected):
        key = self._key(source, expected)

        with self._lock:
            return key in self._inflight

    def _decode(self, source, expected):
        """Return a cached original or perform one protected decode."""
        source = Path(source)
        expected = tuple(expected)

        cached = self.peek(source, expected)

        if cached is not None:
            return cached

        checkpoint()

        # Decode outside the lock. GUI consumers need not wait
        # for unrelated sources being decoded by a worker.
        image, _ = read_thumbnail(
            source,
            self.maximum_size,
            allow_upscale=False,
        )

        if image.isNull():
            raise ValueError("Original image preview unavailable")

        display = QColorSpace(
            QColorSpace.NamedColorSpace.SRgb
        )

        space = image.colorSpace()

        if space.isValid() and space != display:
            image = image.convertedToColorSpace(display)

            if image.isNull():
                raise ValueError(
                    "Cannot display the embedded color profile"
                )

        checkpoint()
        check_source(source, expected)

        key = self._key(source, expected)
        size = image.sizeInBytes()

        with self._lock:
            self.misses += 1

            existing = self._entries.get(key)

            if existing is not None:
                self._entries.move_to_end(key)
                return QImage(existing)

            if size <= self.maximum_bytes:
                while (
                    self._entries
                    and self._used_bytes + size > self.maximum_bytes
                ):
                    _, removed = self._entries.popitem(last=False)
                    self._used_bytes -= removed.sizeInBytes()
                    self.evictions += 1

                self._entries[key] = QImage(image)
                self._used_bytes += size

        return image

    def thumbnail(self, source, expected, size):
        """Derive a smaller table thumbnail from the shared original."""
        image = self.get(source, expected)

        return image.scaled(
            QSize(size),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._used_bytes = 0
