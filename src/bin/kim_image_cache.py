"""Bounded invocation-private original-image cache."""

from collections import OrderedDict
from pathlib import Path
from threading import Event, RLock

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColorSpace, QImage

from kim_photo_selection import read_thumbnail
from kim_process import check_source, checkpoint



def remember_bounded(
    entries, key, value, *,
    measure, maximum_bytes,
    maximum_entries=None,
    used_bytes=None,
):
    """Insert a recent value and evict oldest entries to meet both budgets.

    The caller owns synchronization and value qualification.
    Existing insertion order defines the eviction order.
    """
    if used_bytes is None:
        used = sum(measure(item) for item in entries.values())
    else:
        used = used_bytes

    if key in entries:
        used -= measure(entries.pop(key))

    entries[key] = value
    used += measure(value)
    evicted = 0

    while entries and (
        used > maximum_bytes
        or (
            maximum_entries is not None
            and len(entries) > maximum_entries
        )
    ):
        oldest = next(iter(entries))
        used -= measure(entries.pop(oldest))
        evicted += 1

    return used, evicted


from kim_process import trace_span as _trace_span, trace_count as _trace_count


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
        self._generation = 0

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
            _trace_count("cache.original.hit", 1)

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
                    image = self._entries.get(key)

                    if image is not None:
                        self._entries.move_to_end(key)
                        self.hits += 1
                        _trace_count("cache.original.hit", 1)
                        result = QImage(image)
                        event = None
                        owner = False
                    else:
                        result = None
                        event = Event()
                        self._inflight[key] = event
                        generation = self._generation
                        owner = True
                else:
                    result = None
                    owner = False

            if result is not None:
                check_source(source, expected)
                return result

            if owner:
                try:
                    return self._decode(source, expected, generation)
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

    @_trace_span("cache.original.decode")
    def _decode(self, source, expected, generation):
        """Return a cached original or perform one protected decode."""
        source = Path(source)
        expected = tuple(expected)

        check_source(source, expected)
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
            if generation != self._generation:
                return image

            self.misses += 1
            _trace_count("cache.original.miss", 1)

            existing = self._entries.get(key)

            if existing is not None:
                self._entries.move_to_end(key)
                return QImage(existing)

            if size <= self.maximum_bytes:
                self._used_bytes, evicted = remember_bounded(
                    self._entries,
                    key,
                    QImage(image),
                    measure=lambda value: value.sizeInBytes(),
                    maximum_bytes=self.maximum_bytes,
                    used_bytes=self._used_bytes,
                )
                self.evictions += evicted
                _trace_count("cache.original.eviction", evicted)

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
            self._generation += 1
            _trace_count("cache.original.invalidation", len(self._entries))
            self._entries.clear()
            self._used_bytes = 0
