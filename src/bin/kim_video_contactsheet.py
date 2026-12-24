"""KIMng video contact sheet designer and raster compositor."""

import re
import sys
from pathlib import Path

# Video contact sheets share one compositor between preview and production.

import json
import math
import os
import subprocess

from kim_process import identity
from kim_process import (
    ProcessCancelled,
    inspection_context,
    run_bounded_process,
)


CONTACT_DEFAULTS = {
    "columns": 4,
    "rows": 4,
    "width": 480,
    "height": 270,
    "spacing": 8,
    "margin": 12,
    "fit": "fit",
    "range": "entire",
    "start": 0.0,
    "end": 0.0,
    "background": "#171717",
    "foreground": "#ffffff",
    "font": 18,
    "timestamps": True,
    "position": "below",
    "header": True,
    "technical": True,
    "format": "jpg",
    "quality": 90,
    "compression": 6,
    "aspect_lock": True,
}


def validate_contact_settings(config):
    for key, minimum, maximum in (
        ("columns", 1, 10), ("rows", 1, 10),
        ("width", 120, 1920), ("height", 90, 1920),
        ("spacing", 0, 100), ("margin", 0, 200),
        ("font", 10, 64), ("quality", 1, 100),
        ("compression", 0, 9),
    ):
        value = config[key]
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f"Invalid contact sheet setting: {key}")

    for key, choices in (
        ("fit", ("fit", "fill")),
        ("range", ("entire", "custom")),
        ("position", ("above", "below", "overlay")),
        ("format", ("jpg", "png")),
    ):
        if config[key] not in choices:
            raise ValueError(f"Invalid contact sheet setting: {key}")

    for key in (
        "timestamps", "header", "technical", "aspect_lock",
    ):
        if type(config[key]) is not bool:
            raise ValueError(f"Invalid contact sheet setting: {key}")

    for key in ("background", "foreground"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", config[key]):
            raise ValueError(f"Invalid color: {key}")

    for key in ("start", "end"):
        value = config[key]
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Invalid sampling range")
        if not 0 <= value <= 86400:
            raise ValueError("Sampling range exceeds supported limits")

    if config["range"] == "custom":
        if config["end"] and config["end"] <= config["start"]:
            raise ValueError("End time must be after start time")

    if config["columns"] * config["rows"] > 64:
        raise ValueError("A contact sheet supports at most 64 frames")

    width, height = contact_dimensions(config)

    if max(width, height) > 12000 or width * height > 32000000:
        raise ValueError(
            "Output exceeds the 32 megapixel or 12,000 pixel limit"
        )

    return config


def contact_dimensions(config):
    columns, rows = config["columns"], config["rows"]
    width, height = config["width"], config["height"]
    margin, gap = config["margin"], config["spacing"]

    line_height = math.ceil(config["font"] * 1.6)

    caption = (
        line_height
        if config["timestamps"] and config["position"] != "overlay"
        else 0
    )

    header = (
        line_height *
        (int(config["header"]) + int(config["technical"]))
    )

    if header:
        header += gap

    return (
        2 * margin + columns * width + (columns - 1) * gap,
        2 * margin + header + rows * (height + caption)
        + (rows - 1) * gap,
    )


def contact_stamp(source):
    return list(identity(str(source)))


def check_contact_source(config, source):
    source = str(source)

    expected = config.get("sources", {}).get(source)

    if expected is None or contact_stamp(source) != expected:
        raise ValueError(
            "Source changed after contact sheet settings were approved: "
            + source
        )


def contact_command(
    args, cancelled=lambda: False, own_group=True,
    *, source=None, expected=None,
):
    """Use shared bounded execution for inspection and frame capture."""
    from kim_process import cancelled as inherited_cancelled

    # Capture the parent context before installing the
    # child callback. Calling cancelled() recursively
    # from the new callback would be incorrect.
    from contextvars import copy_context

    parent_context = copy_context()

    def combined_cancelled():
        return (
            cancelled()
            or parent_context.run(inherited_cancelled)
        )

    with inspection_context(cancelled=combined_cancelled):
        try:
            if source is None:
                result = run_bounded_process(
                    args,
                    stdin=subprocess.DEVNULL,
                    limit=32 * 1024 * 1024,
                    timeout=90,
                    own_group=own_group,
                )
            else:
                from kim_video_process import protected_video_command

                result = protected_video_command(
                    source,
                    args,
                    expected=expected,
                    own_group=own_group,
                )
        except ProcessCancelled:
            raise
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "Video inspection or extraction timed out"
            ) from exc

        if combined_cancelled():
            raise ProcessCancelled("Contact sheet cancelled")

    if result.returncode:
        raise RuntimeError(
            result.stderr.decode("utf-8", errors="replace").strip()
            or "Video processing failed"
        )

    return result.stdout


def contact_probe(source, cancelled=lambda: False, own_group=True):
    before = contact_stamp(source)

    output = contact_command([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries",
        "format=duration,size:stream=width,height,codec_name,"
        "avg_frame_rate,duration:stream_side_data=rotation",
        "-of", "json", "-i", str(source),
    ], cancelled, own_group, source=source, expected=before)

    data = json.loads(output)

    if not data.get("streams"):
        raise ValueError("No video stream found")

    stream = data["streams"][0]
    container = data.get("format", {})

    duration = None

    for value in (
        stream.get("duration"),
        container.get("duration"),
    ):
        try:
            number = float(value)
        except (ValueError, TypeError):
            continue

        if math.isfinite(number) and number > 0:
            duration = number
            break

    if duration is None:
        raise ValueError("Video duration is unavailable")

    width = int(stream.get("width", 0))
    height = int(stream.get("height", 0))

    if width < 1 or height < 1:
        raise ValueError("Video dimensions are unavailable")

    try:
        numerator, denominator = (
            stream.get("avg_frame_rate", "0/1").split("/")
        )
        fps = float(numerator) / float(denominator)
    except (ValueError, ZeroDivisionError):
        fps = 0

    rotation = 0.0

    for side_data in stream.get("side_data_list", []):
        if "rotation" not in side_data:
            continue

        rotation = float(side_data["rotation"])

        if not math.isfinite(rotation):
            raise ValueError("Invalid video display rotation.")

        break

    normalized_rotation = rotation % 360

    if math.isclose(
        normalized_rotation % 90, 0, abs_tol=0.001
    ):
        display_width, display_height = (
            (height, width)
            if round(normalized_rotation / 90) % 2
            else (width, height)
        )
    else:
        # Arbitrary display transforms must not produce
        # an inaccurate reviewed geometry.
        display_width = display_height = None

    if contact_stamp(source) != before:
        raise ValueError("Video changed during inspection")

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "rotation": rotation,
        "display_width": display_width,
        "display_height": display_height,
        "codec": stream.get("codec_name", "Unknown"),
        "fps": fps,
        "size": before[2],
        "identity": before,
        "name": Path(source).name,
    }


def contact_interval(config, info):
    duration = info["duration"]

    if config["range"] == "entire":
        return 0.0, duration

    start = float(config["start"])
    end = float(config["end"]) or duration

    if not 0 <= start < end <= duration + 0.001:
        raise ValueError(
            "Selected sampling range is outside this video"
        )

    return start, min(end, duration)


def contact_times(config, info):
    start, end = contact_interval(config, info)
    count = config["columns"] * config["rows"]

    # Use the center of each equal sampling interval, rather
    # than seeking directly to the end of the video.
    return [
        start + (end - start) * (index + 0.5) / count
        for index in range(count)
    ]


def contact_time_label(seconds):
    milliseconds = max(0, round(seconds * 1000))
    total, fraction = divmod(milliseconds, 1000)
    hours, remaining = divmod(total, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{fraction:03d}"


def contact_extract(source, config, info, edge,
                    cancelled=lambda: False, own_group=True, *, parallel=False):
    from threading import Event
    from kim_process import ProcessCancelled

    stop = Event()

    def frame_cancelled():
        return stop.is_set() or cancelled()

    def extract_frame(timestamp):
        from kim_process import checkpoint, ProcessCancelled

        checkpoint()

        if frame_cancelled():
            raise ProcessCancelled("Contact sheet cancelled")

        # Filter expressions contain numeric settings only.
        # Source filenames are ordinary subprocess arguments.
        def extract_at(position):
            return contact_command([
                "ffmpeg", "-hide_banner", "-v", "error",
                "-nostdin", "-threads", "2",
                "-ss", f"{position:.6f}",
                "-i", str(source),
                "-map", "0:v:0", "-an", "-sn",
                "-frames:v", "1",
                "-vf",
                f"scale={edge}:{edge}:"
                "force_original_aspect_ratio=decrease",
                "-threads", "1",
                "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            ], frame_cancelled, own_group,
                source=source, expected=info["identity"])

        payload = extract_at(timestamp)

        # A very short or sparse video may have no decoded
        # frame at a requested seek position. Use an earlier
        # position only for an empty successful extraction.
        actual_position = timestamp

        if not payload:
            actual_position = max(
                0.0,
                timestamp - max(0.1, 1.0 / max(info["fps"], 1.0)),
            )
            payload = extract_at(actual_position)

        if not payload:
            actual_position = 0.0
            payload = extract_at(actual_position)

        from PySide6.QtGui import QImage
        image = QImage.fromData(payload, "PNG")

        if image.isNull():
            raise ValueError(
                "Unable to decode sampled video frame at "
                + contact_time_label(timestamp)
            )

        return actual_position, image

    timestamps = list(contact_times(config, info))

    if parallel and len(timestamps) > 1:
        from concurrent.futures import (
            ThreadPoolExecutor, wait, FIRST_COMPLETED,
        )
        from contextvars import copy_context

        frames = [None] * len(timestamps)
        workers = min(3, len(timestamps))
        pool = ThreadPoolExecutor(max_workers=workers)
        pending = {}
        next_index = 0

        try:
            while next_index < len(timestamps) or pending:
                while next_index < len(timestamps) and len(pending) < workers:
                    if frame_cancelled():
                        raise ProcessCancelled("Contact sheet cancelled")

                    index = next_index
                    next_index += 1
                    future = pool.submit(
                        copy_context().run, extract_frame, timestamps[index]
                    )
                    pending[future] = index

                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    index = pending.pop(future)
                    frames[index] = future.result()
        finally:
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
    else:
        frames = [extract_frame(timestamp) for timestamp in timestamps]

    if contact_stamp(source) != info["identity"]:
        raise ValueError("Video changed during frame extraction")

    return frames


def contact_compose(config, info, frames, preview=False):
    _load_qt_classes()
    validate_contact_settings(config)

    full_width, full_height = contact_dimensions(config)

    scale = (
        min(1.0, 1000 / full_width, 850 / full_height)
        if preview else 1.0
    )

    canvas = QImage(
        max(1, round(full_width * scale)),
        max(1, round(full_height * scale)),
        QImage.Format_RGB32,
    )

    if canvas.isNull():
        raise MemoryError("Cannot allocate contact sheet canvas")

    background = QColor(config["background"])
    foreground = QColor(config["foreground"])

    canvas.fill(background)

    painter = QPainter(canvas)

    try:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.scale(scale, scale)

        columns = config["columns"]
        width, height = config["width"], config["height"]
        gap, margin = config["spacing"], config["margin"]
        line = math.ceil(config["font"] * 1.6)

        caption_height = (
            line
            if config["timestamps"] and config["position"] != "overlay"
            else 0
        )

        y = margin
        content_width = full_width - 2 * margin

        def text(rect, value, bold=False, centered=False):
            font = painter.font()
            font.setPixelSize(config["font"])
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(foreground)

            value = painter.fontMetrics().elidedText(
                str(value), Qt.ElideRight,
                max(1, int(rect.width()) - 4),
            )

            painter.drawText(
                rect,
                Qt.AlignVCenter |
                (Qt.AlignHCenter if centered else Qt.AlignLeft),
                value,
            )

        if config["header"]:
            text(
                QRectF(margin, y, content_width, line),
                info["name"], bold=True,
            )
            y += line

        if config["technical"]:
            details = (
                f'{info["width"]} × {info["height"]}  |  '
                f'{contact_time_label(info["duration"])}  |  '
                f'{info["codec"].upper()}  |  '
                f'{info["fps"]:.2f} FPS  |  '
                f'{info["size"] / 1048576:.1f} MiB'
            )
            text(QRectF(margin, y, content_width, line), details)
            y += line

        if config["header"] or config["technical"]:
            y += gap

        capacity = columns * config["rows"]

        if len(frames) != capacity:
            raise ValueError("Incomplete contact sheet frame inventory")

        for index, (timestamp, image) in enumerate(frames):
            row, column = divmod(index, columns)

            x = margin + column * (width + gap)
            top = y + row * (height + caption_height + gap)

            picture_top = top

            if config["timestamps"] and config["position"] == "above":
                picture_top += line

            picture = QRectF(x, picture_top, width, height)

            painter.fillRect(picture, background)

            iw, ih = image.width(), image.height()

            if config["fit"] == "fill":
                factor = max(width / iw, height / ih)

                crop_width = width / factor
                crop_height = height / factor

                source_rect = QRectF(
                    (iw - crop_width) / 2,
                    (ih - crop_height) / 2,
                    crop_width, crop_height,
                )

                target_rect = picture

            else:
                factor = min(width / iw, height / ih)

                target_rect = QRectF(
                    picture.center().x() - iw * factor / 2,
                    picture.center().y() - ih * factor / 2,
                    iw * factor, ih * factor,
                )

                source_rect = QRectF(0, 0, iw, ih)

            painter.drawImage(target_rect, image, source_rect)

            if config["timestamps"]:
                position = config["position"]

                if position == "above":
                    caption = QRectF(x, top, width, line)
                elif position == "below":
                    caption = QRectF(x, picture.bottom(), width, line)
                else:
                    caption = QRectF(
                        x, picture.bottom() - line, width, line
                    )
                    overlay = QColor(background)
                    overlay.setAlpha(205)
                    painter.fillRect(caption, overlay)

                text(
                    caption,
                    contact_time_label(timestamp),
                    centered=True,
                )

    finally:
        painter.end()

    return canvas





def write_contact_image(path, config, image):
    from PySide6.QtCore import QFile, QIODevice
    from PySide6.QtGui import QImageReader, QImageWriter
    file = QFile(str(path))

    if not file.open(
        QIODevice.OpenModeFlag.WriteOnly |
        QIODevice.OpenModeFlag.NewOnly
    ):
        raise OSError(file.errorString())

    try:
        fmt = b"jpeg" if config["format"] == "jpg" else b"png"

        writer = QImageWriter(file, fmt)

        if config["format"] == "jpg":
            writer.setQuality(config["quality"])
        else:
            # Qt PNG quality controls the compression effort
            # inversely, not the pixel fidelity.
            writer.setQuality(
                round(100 * (9 - config["compression"]) / 9)
            )

        if not writer.write(image):
            raise OSError(writer.errorString())

        if not file.flush():
            raise OSError(file.errorString())

    finally:
        file.close()

    reader = QImageReader(str(path))

    if not reader.canRead():
        raise ValueError("Encoded contact sheet is unreadable")

    if (
        reader.size().width(),
        reader.size().height(),
    ) != contact_dimensions(config):
        raise ValueError("Encoded contact sheet dimensions changed")

    if reader.read().isNull():
        raise ValueError("Encoded contact sheet failed decoding")


_QT_CLASS_NAMES = (
    "ContactFrameWorker",
    "ContactPreview",
    "_ContactPreload",
    "ContactPreviewPrefetch",
    "VideoContactDesigner",
    "_contact_frame_cache",
    "QPainter",
    "QImage",
    "QColor",
    "QRectF",
    "Qt",
)
_QT_CLASSES_LOADED = False


def _load_qt_classes():
    global _QT_CLASSES_LOADED
    global ContactFrameWorker, ContactPreview, _ContactPreload, ContactPreviewPrefetch, VideoContactDesigner
    global _contact_frame_cache, QPainter, QImage, QColor, QRectF, Qt
    if _QT_CLASSES_LOADED:
        return
    from PySide6.QtCore import Qt as _Qt, QRectF as _QRectF, QThread, Signal, QTimer, QSettings, QFile, QIODevice
    from PySide6.QtGui import QColor as _QColor, QImage as _QImage, QImageReader, QImageWriter, QPainter as _QPainter, QPixmap, QIcon
    Qt, QRectF, QColor, QImage, QPainter = _Qt, _QRectF, _QColor, _QImage, _QPainter
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QColorDialog, QComboBox, QDialog,
        QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
        QLabel, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
        QSpinBox, QSplitter, QVBoxLayout, QWidget,
    )
    from kim_dialog_buttons import style_button_box

    class ContactFrameWorker(QThread):
        ready = Signal(object, object, object)
        failed = Signal(object, str)

        def __init__(
            self, key, source, config, parent=None, *, info=None
        ):
            super().__init__(parent)
            self.key = key
            self.source = source
            self.config = dict(config)
            self.info = info

        def run(self):
            try:
                info = (
                    self.info
                    if self.info is not None
                    else contact_probe(
                        self.source, self.isInterruptionRequested
                    )
                )

                frames = contact_extract(
                    self.source, self.config, info, 640,
                    self.isInterruptionRequested,
                    parallel=True,
                )

                if not self.isInterruptionRequested():
                    self.ready.emit(self.key, info, frames)

            except Exception as exc:
                if not self.isInterruptionRequested():
                    self.failed.emit(self.key, str(exc))


    from collections import OrderedDict

    # Shared by Settings and Review for this invocation.
    _contact_frame_cache = OrderedDict()


    class ContactPreview(QWidget):
        changed = Signal(bool)

        def __init__(self, parent=None):
            super().__init__(parent)

            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)

            self.image = QLabel()
            self.image.setAlignment(Qt.AlignCenter)
            self.image.setMinimumHeight(220)
            self.image.setMinimumWidth(0)
            self.image.setSizePolicy(
                QSizePolicy.Ignored, QSizePolicy.Expanding
            )

            self.status = QLabel("Loading video frames…")
            self.status.setWordWrap(True)
            self.status.setTextFormat(Qt.PlainText)

            layout.addWidget(self.image, 1)
            layout.addWidget(self.status)

            self.worker = None
            self.key = None
            self.cache = None
            self.frame_cache = _contact_frame_cache
            self.source = None
            self.config = None
            self.observation = None
            self.pixmap = None
            self.closing = False

            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.setInterval(300)
            self.timer.timeout.connect(self.start)

        def request(self, source, config, *, info=None):
            if self.closing:
                return

            self.source = str(source)
            self.config = dict(config)
            self.observation = info

            try:
                validate_contact_settings(config)

                stamp = tuple(contact_stamp(self.source))

                if "sources" in config:
                    check_contact_source(config, self.source)

                key = (
                    self.source, stamp,
                    config["columns"], config["rows"],
                    config["range"], config["start"], config["end"],
                )

            except Exception as exc:
                self.invalidate(str(exc))
                return

            self.key = key

            cached = self.frame_cache.get(key)
            if cached is not None:
                self.frame_cache.move_to_end(key)
                self.cache = cached

            if self.cache is not None and self.cache[0] == key:
                self.timer.stop()
                if self.worker is not None and self.worker.key != key:
                    self.worker.requestInterruption()
                self.compose()
                return

            self.changed.emit(False)

            self.status.setText("Loading video frames…")
            self.image.clear()
            self.pixmap = None

            if self.worker is not None:
                if self.worker.key != key:
                    self.worker.requestInterruption()
                return

            self.timer.start()

        def invalidate(self, message):
            self.timer.stop()
            self.key = None
            self.pixmap = None
            self.image.clear()
            self.status.setText(message)
            self.changed.emit(False)

            if self.worker is not None:
                self.worker.requestInterruption()

        def start(self):
            if self.closing or self.key is None or self.worker is not None:
                return

            cached = self.frame_cache.get(self.key)
            if cached is not None:
                self.frame_cache.move_to_end(self.key)
                self.cache = cached

            if self.cache is not None and self.cache[0] == self.key:
                self.compose()
                return

            worker = ContactFrameWorker(
                self.key, self.source, self.config, self,
                info=self.observation,
            )

            self.worker = worker

            worker.ready.connect(self.receive)
            worker.failed.connect(self.failure)
            worker.finished.connect(self.finished)
            worker.start()

        def receive(self, key, info, frames):
            if self.closing or key != self.key:
                return

            self.cache = (key, info, frames)

            from kim_image_cache import remember_bounded

            remember_bounded(
                self.frame_cache, key, self.cache,
                measure=lambda entry: sum(
                    image.sizeInBytes() for _, image in entry[2]
                ),
                maximum_bytes=256 * 1024 * 1024,
                maximum_entries=8,
            )
            self.compose()

        def failure(self, key, message):
            if not self.closing and key == self.key:
                self.invalidate(message)

        def finished(self):
            worker, self.worker = self.worker, None

            if worker is not None:
                previous = worker.key
                worker.wait()
                worker.deleteLater()

                if (
                    not self.closing
                    and self.key is not None
                    and (
                        self.key != previous
                        or worker.isInterruptionRequested()
                    )
                    and (
                        self.cache is None
                        or self.cache[0] != self.key
                    )
                ):
                    self.timer.start()

        def compose(self):
            if self.closing or self.cache is None:
                return

            try:
                _, info, frames = self.cache

                if contact_stamp(self.source) != info["identity"]:
                    raise ValueError("Video changed; reload the preview")

                image = contact_compose(
                    self.config, info, frames, preview=True
                )

                self.pixmap = QPixmap.fromImage(image)
                self.fit_preview()

                self.status.setText(
                    f'{len(frames)} sampled frames'
                )

                self.status.setToolTip(
                    "Reduced-resolution preview. "
                    "Timestamps indicate requested seek positions."
                )
                self.changed.emit(True)

            except Exception as exc:
                self.invalidate(str(exc))

        def fit_preview(self):
            if self.pixmap is not None:
                self.image.setPixmap(self.pixmap.scaled(
                    self.image.size(),
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                ))

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self.fit_preview()

        def shutdown(self):
            self.closing = True
            self.timer.stop()

            if self.worker is not None:
                worker = self.worker
                worker.requestInterruption()
                worker.wait()
                self.worker = None
                worker.deleteLater()


    class _ContactPreload(ContactPreview):
        completed = Signal()

        def compose(self):
            if self.closing or self.cache is None:
                return

            try:
                if contact_stamp(self.source) != self.cache[1]["identity"]:
                    raise ValueError("Video changed during preload")
            except Exception as exc:
                self.invalidate(str(exc))
                return

            self.completed.emit()

        def invalidate(self, message):
            super().invalidate(message)
            self.completed.emit()


    class ContactPreviewPrefetch:
        """Preload neighboring videos with one background preview worker."""

        def __init__(self, parent, sources):
            self.sources = list(sources)
            self.positions = {
                source: index for index, (source, _) in enumerate(self.sources)
            }
            self.preview = _ContactPreload(parent)
            self.preview.hide()

            self.timer = QTimer(parent)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self.advance)
            self.preview.completed.connect(self.completed)

            self.queue = []
            self.config = None
            self.signature = None
            self.resetting = False
            self.closed = False

        def update(self, selected, config):
            if self.closed:
                return

            signature = None
            if selected in self.positions:
                try:
                    signature = (
                        selected, tuple(contact_stamp(selected)),
                        config["columns"], config["rows"],
                        config["range"], config["start"], config["end"],
                    )
                except (KeyError, OSError, ValueError):
                    pass

            if signature == self.signature:
                return

            self.signature = signature
            self.timer.stop()
            self.queue.clear()

            self.resetting = True
            try:
                self.preview.invalidate("Preload selection changed")
            finally:
                self.resetting = False

            if signature is None:
                return

            self.config = dict(config)
            position = self.positions[selected]

            # Limit speculative work to three neighboring videos.
            for offset in range(1, min(4, len(self.sources))):
                index = (position + offset) % len(self.sources)
                self.queue.append(self.sources[index])

            if self.queue:
                # The selected preview starts after its 300 ms debounce.
                self.timer.start(400)

        def advance(self):
            if self.closed or not self.queue:
                return

            source, info = self.queue.pop(0)
            self.preview.request(source, self.config, info=info)

        def completed(self):
            if not self.closed and not self.resetting and self.queue:
                self.timer.start(0)

        def shutdown(self):
            self.closed = True
            self.timer.stop()
            self.queue.clear()
            self.preview.shutdown()


    class VideoContactDesigner(QDialog):
        def __init__(self, grid, fmt, sources, *,
                     previous=None, destination="", naming=None,
                     inspected=None):
            super().__init__()

            from kim_video_frames import video_naming_preferences

            self.naming = (
                video_naming_preferences()
                if naming is None
                else {
                    "naming_position": naming["naming_position"],
                    "affixes": dict(naming["affixes"]),
                }
            )

            self.approved_settings = None
            self.approved_observations = {}
            self.sources = list(sources)

            if inspected is None:
                from kim_video_workflow import (
                    inspect_sources,
                    selected_sources,
                )

                inspected = inspect_sources(
                    selected_sources(self.sources),
                    contact_probe,
                )

            self.inspected_records = {
                record["source"]: record
                for record in inspected
            }

            self.preview_source = next(
                (
                    record["source"]
                    for record in inspected
                    if record.get("info")
                ),
                None,
            )

            self.preferences = QSettings("KIMng", "VideoContactSheet")
            self.controls = {}
            self.colors = {}
            self.updating_ratio = False

            config = dict(CONTACT_DEFAULTS)
            config["format"] = fmt

            try:
                columns, rows = map(int, grid.split("x"))
                config.update(columns=columns, rows=rows)
            except ValueError:
                pass

            try:
                saved = json.loads(
                    self.preferences.value("settings", "{}")
                )

                config.update({
                    key: saved[key]
                    for key in CONTACT_DEFAULTS if key in saved
                })

                if previous is not None:
                    config.update({
                        key: previous[key]
                        for key in CONTACT_DEFAULTS
                    })

                validate_contact_settings(config)

            except (ValueError, TypeError, KeyError, OSError):
                config = dict(CONTACT_DEFAULTS)

            self.ratio = config["width"] / config["height"]

            from kim_review_ui import DestinationControls
            from kim_dialog_buttons import configure_review_button
            from kim_destination import validate_shared_directory
            from PySide6.QtWidgets import QTabWidget, QFrame, QLineEdit

            self.setWindowTitle("KIMng - Create Video Contact Sheet - Settings")
            self.resize(1160, 780)

            outer = QVBoxLayout(self)

            outer.addWidget(QLabel(
                f"{len(sources)} selected "
                f"{'video' if len(sources) == 1 else 'videos'}. "
                "Original videos are not modified."
            ))

            splitter = QSplitter(Qt.Horizontal)
            splitter.setChildrenCollapsible(False)
            outer.addWidget(splitter, 1)

            self.settings_tabs = QTabWidget()
            self.settings_tabs.setMinimumWidth(390)
            self.settings_tabs.setAccessibleName(
                "Contact sheet settings"
            )
            splitter.addWidget(self.settings_tabs)
            self.settings_splitter = splitter

            preview_panel = QWidget()
            right = QVBoxLayout(preview_panel)
            splitter.addWidget(preview_panel)
            splitter.setStretchFactor(0, 1)
            splitter.setStretchFactor(1, 2)
            splitter.setSizes([430, 730])

            from kim_video_workflow_ui import create_video_inventory

            self.preview = ContactPreview(self)
            self.preview_prefetch = ContactPreviewPrefetch(
                self,
                [
                    (record["source"], record["info"])
                    for record in inspected
                    if record.get("info")
                ],
            )

            preview_splitter = QSplitter(Qt.Horizontal)
            preview_splitter.setChildrenCollapsible(False)

            def select_preview_source(source):
                self.preview_source = source

                if hasattr(self, "review_button"):
                    self.refresh()

            inventory, self.update_inventory = create_video_inventory(
                self,
                inspected,
                show_contact_sheet=False,
                source_changed=select_preview_source,
                settings_key="contactDesignerInventory",
            )

            self.update_inventory([
                {
                    "source": record["source"],
                    "status": "change" if record.get("info") else "error",
                    "detail": record.get("error", "Inspected video"),
                }
                for record in inspected
            ])

            preview_splitter.addWidget(inventory)
            preview_splitter.addWidget(self.preview)
            preview_splitter.setStretchFactor(0, 1)
            preview_splitter.setStretchFactor(1, 2)
            preview_splitter.setSizes([300, 550])

            self.preview_splitter = preview_splitter

            saved_preview_splitter = self.preferences.value(
                "previewSplitter"
            )

            if saved_preview_splitter is not None:
                preview_splitter.restoreState(saved_preview_splitter)

            right.addWidget(preview_splitter, 1)

            self.estimate = QLabel()
            self.estimate.setTextFormat(Qt.PlainText)
            self.estimate.setWordWrap(True)
            right.addWidget(self.estimate)

            def group(title):
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.NoFrame)
                scroll.setHorizontalScrollBarPolicy(
                    Qt.ScrollBarAlwaysOff
                )

                panel = QWidget()
                outer_form = QVBoxLayout(panel)
                outer_form.setContentsMargins(12, 12, 12, 12)

                form = QFormLayout()
                form.setFieldGrowthPolicy(
                    QFormLayout.AllNonFixedFieldsGrow
                )
                form.setRowWrapPolicy(
                    QFormLayout.WrapLongRows
                )

                outer_form.addLayout(form)
                outer_form.addStretch(1)
                scroll.setWidget(panel)

                self.settings_tabs.addTab(scroll, title)
                return form

            def spin(form, key, label, minimum, maximum, suffix=""):
                widget = QSpinBox()
                widget.setRange(minimum, maximum)
                widget.setValue(config[key])
                widget.setSuffix(suffix)
                widget.setMaximumWidth(150)
                widget.setAccessibleName(label)
                form.addRow(label + ":", widget)
                self.controls[key] = widget
                return widget

            def choice(form, key, label, options):
                widget = QComboBox()

                for caption, value in options:
                    widget.addItem(caption, value)

                widget.setCurrentIndex(widget.findData(config[key]))
                widget.setAccessibleName(label)
                form.addRow(label + ":", widget)
                self.controls[key] = widget
                return widget

            def check(form, key, label):
                widget = QCheckBox(label)
                widget.setChecked(config[key])
                form.addRow(widget)
                self.controls[key] = widget
                return widget

            def seconds(form, key, label):
                widget = QDoubleSpinBox()
                widget.setRange(0, 86400)
                widget.setDecimals(3)
                widget.setSuffix(" s")
                widget.setValue(config[key])
                form.addRow(label + ":", widget)
                self.controls[key] = widget
                return widget

            def color(form, key, label):
                button = QPushButton()

                self.colors[key] = QColor(config[key])

                def update():
                    value = self.colors[key].name()
                    button.setText(value)
                    swatch = QPixmap(20, 16)
                    swatch.fill(self.colors[key])
                    button.setIcon(QIcon(swatch))

                def choose_color():
                    value = QColorDialog.getColor(
                        self.colors[key], self, label
                    )

                    if value.isValid():
                        self.colors[key] = value
                        update()
                        self.refresh()

                button.clicked.connect(choose_color)
                update()
                form.addRow(label + ":", button)

            form = group("Layout")

            spin(form, "columns", "Columns", 1, 10)
            spin(form, "rows", "Rows", 1, 10)
            width = spin(form, "width", "Frame width", 120, 1920, " px")
            height = spin(form, "height", "Frame height", 90, 1920, " px")
            lock = check(form, "aspect_lock", "Lock frame aspect ratio")

            spin(form, "spacing", "Cell spacing", 0, 100, " px")
            spin(form, "margin", "Outer margin", 0, 200, " px")

            choice(form, "fit", "Placement", [
                ("Fit without cropping", "fit"),
                ("Fill with center crop", "fill"),
            ])

            form = group("Sampling")

            choice(form, "range", "Time range", [
                ("Entire video", "entire"),
                ("Selected range", "custom"),
            ])

            seconds(form, "start", "Start time")
            end = seconds(form, "end", "End time")
            end.setSpecialValueText("End of video")

            form = group("Appearance")

            color(form, "background", "Background")
            color(form, "foreground", "Text color")
            spin(form, "font", "Font size", 10, 64, " px")

            check(form, "timestamps", "Show timestamps")

            choice(form, "position", "Timestamp position", [
                ("Above frame", "above"),
                ("Below frame", "below"),
                ("Overlay at bottom", "overlay"),
            ])

            check(form, "header", "Show video filename")
            check(form, "technical", "Show technical information")

            form = group("Output")

            choice(form, "format", "Image format", [
                ("JPEG", "jpg"), ("PNG", "png"),
            ])

            spin(form, "quality", "JPEG quality", 1, 100)
            spin(form, "compression", "PNG compression", 0, 9)

            separator = QFrame()
            separator.setFrameShape(QFrame.HLine)
            outer.addWidget(separator)

            self.destination_controls = DestinationControls(
                destination,
                str(Path(sources[0]).parent),
                "Choose contact sheet destination",
                parent=self,
                preserve_alias=True,
            )

            self.filename_overrides = dict(
                (previous or {}).get("filenames", {})
            )

            self.filename_custom = (
                len(self.sources) == 1
                and self.sources[0] in self.filename_overrides
            )

            self.filename_format = config["format"]
            self.filename_editor = None

            if len(self.sources) == 1:
                self.filename_editor = QLineEdit()
                self.filename_editor.setAccessibleName(
                    "Contact sheet output filename"
                )

                if self.filename_custom:
                    self.filename_editor.setText(
                        self.filename_overrides[self.sources[0]]
                    )

                filename_form = QFormLayout()
                filename_form.addRow(
                    "Filename:", self.filename_editor
                )
                outer.addLayout(filename_form)

            else:
                filename_notice = QLabel(
                    "Filenames: Generated individually. "
                    "Edit filenames in Review Changes."
                )
                filename_notice.setWordWrap(True)
                outer.addWidget(filename_notice)

            outer.addWidget(self.destination_controls)

            self.destination_error = QLabel()
            self.destination_error.setWordWrap(True)
            self.destination_error.setVisible(False)
            outer.addWidget(self.destination_error)

            self.preview_ready = False

            def update_destination(*_):
                try:
                    directory = validate_shared_directory(
                        self.destination_controls.entry.text(),
                        preserve_alias=True,
                    )
                    self.refresh_filename(directory)
                    self.destination_error.clear()
                    self.destination_error.hide()
                    valid = True
                except ValueError as exc:
                    self.destination_error.setText(str(exc))
                    self.destination_error.show()
                    valid = False

                self.review_button.setEnabled(
                    self.preview_ready and valid
                )

            def destination_submitted(directory):
                self.destination_controls.set_current(directory)
                update_destination()

            def preview_changed(ready):
                self.preview_ready = ready
                update_destination()

            self.update_output_controls = update_destination

            if self.filename_editor is not None:
                def filename_edited(_):
                    self.filename_custom = True
                    update_destination()

                self.filename_editor.textEdited.connect(
                    filename_edited
                )

            self.destination_controls.edited.connect(
                update_destination
            )
            self.destination_controls.submitted.connect(
                destination_submitted
            )
            self.destination_controls.entry.editingFinished.connect(
                self.destination_controls.submit
            )

            buttons = QDialogButtonBox(
                QDialogButtonBox.Ok | QDialogButtonBox.Cancel
            )

            style_button_box(buttons)

            self.review_button = buttons.button(QDialogButtonBox.Ok)
            configure_review_button(self.review_button)
            self.review_button.setEnabled(False)

            buttons.accepted.connect(self.accept_settings)
            buttons.rejected.connect(self.reject)

            outer.addWidget(buttons)

            def adjust_width(value):
                if lock.isChecked() and not self.updating_ratio:
                    self.updating_ratio = True
                    height.setValue(round(value / self.ratio))
                    self.updating_ratio = False

            def adjust_height(value):
                if lock.isChecked() and not self.updating_ratio:
                    self.updating_ratio = True
                    width.setValue(round(value * self.ratio))
                    self.updating_ratio = False

            width.valueChanged.connect(adjust_width)
            height.valueChanged.connect(adjust_height)

            def update_ratio(checked):
                if checked:
                    self.ratio = width.value() / height.value()

            lock.toggled.connect(update_ratio)

            for widget in self.controls.values():
                if isinstance(widget, QComboBox):
                    widget.currentIndexChanged.connect(self.refresh)
                elif isinstance(widget, QCheckBox):
                    widget.toggled.connect(self.refresh)
                else:
                    widget.valueChanged.connect(self.refresh)

            self.preview.changed.connect(preview_changed)

            geometry = self.preferences.value("geometry")

            if geometry is not None:
                self.restoreGeometry(geometry)

            splitter_state = self.preferences.value("splitter")

            if splitter_state is not None:
                splitter.restoreState(splitter_state)

            self.refresh()

        def settings(self):
            config = {}

            for key, widget in self.controls.items():
                if isinstance(widget, QComboBox):
                    config[key] = widget.currentData()
                elif isinstance(widget, QCheckBox):
                    config[key] = widget.isChecked()
                else:
                    config[key] = widget.value()

            for key, color in self.colors.items():
                config[key] = color.name()

            return config

        def refresh(self, *_):
            config = self.settings()

            custom = config["range"] == "custom"

            self.controls["start"].setEnabled(custom)
            self.controls["end"].setEnabled(custom)
            self.controls["position"].setEnabled(config["timestamps"])

            self.controls["quality"].setEnabled(config["format"] == "jpg")
            self.controls["compression"].setEnabled(config["format"] == "png")

            try:
                validate_contact_settings(config)

                width, height = contact_dimensions(config)

                self.estimate.setText(
                    f'{width:,} × {height:,} px | '
                    f'{width * height / 1000000:.2f} megapixels'
                )

                self.update_output_controls()

                record = self.inspected_records.get(
                    self.preview_source
                )

                if not record or not record.get("info"):
                    self.preview_prefetch.update(None, {})
                    self.preview.invalidate(
                        "Select an inspected video."
                    )
                    return

                self.preview.request(
                    self.preview_source,
                    config,
                    info=record["info"],
                )
                self.preview_prefetch.update(self.preview_source, config)

            except Exception as exc:
                self.preview_prefetch.update(None, {})
                self.estimate.setText(str(exc))
                self.preview.invalidate(str(exc))

        def refresh_filename(self, directory):
            """Keep the filename editor synchronized with the output format."""
            from kim_video_frames import (
                filename_seed,
                validate_output_filename,
            )
            from kim_destination import allocate_derivative

            fmt = self.controls["format"].currentData()
            previous_format = self.filename_format
            self.filename_format = fmt

            if self.filename_editor is None:
                # Preserve custom names when returning from review
                # and changing the selected output format.
                if fmt != previous_format:
                    for source, name in self.filename_overrides.items():
                        if Path(name).suffix.lower() == "." + previous_format:
                            self.filename_overrides[source] = (
                                str(Path(name).with_suffix("." + fmt))
                            )
                return

            source = self.sources[0]

            if self.filename_custom:
                name = self.filename_editor.text()

                if (
                    fmt != previous_format
                    and Path(name).suffix.lower() == "." + previous_format
                ):
                    name = str(Path(name).with_suffix("." + fmt))
                    self.filename_editor.setText(name)

                validate_output_filename(name, fmt)

                # A custom name must never be silently numbered.
                allocate_derivative(
                    source, name, directory, set(),
                    collision_policy="block",
                )

            else:
                seed = filename_seed(
                    source, "contact", fmt, "",
                    self.naming["naming_position"],
                    self.naming["affixes"],
                )

                target, _ = allocate_derivative(
                    source, seed, directory, set(),
                )

                self.filename_editor.setText(Path(target).name)

        def accept_settings(self):
            self.update_output_controls()

            if not self.review_button.isEnabled():
                return

            try:
                config = validate_contact_settings(self.settings())

                if self.preview.cache is None:
                    raise ValueError("Contact sheet preview is unavailable")

                preview_info = self.preview.cache[1]

                source = self.preview_source

                if contact_stamp(source) != preview_info["identity"]:
                    raise ValueError("Video changed; refresh the preview")

                from kim_destination import validate_shared_directory

                config["destination"] = validate_shared_directory(
                    self.destination_controls.entry.text(),
                    preserve_alias=True,
                )

                config["sources"] = {
                    path: contact_stamp(path) for path in self.sources
                }

                filenames = dict(self.filename_overrides)

                if self.filename_editor is not None:
                    source = self.sources[0]

                    if self.filename_custom:
                        filenames[source] = (
                            self.filename_editor.text()
                        )
                    else:
                        filenames.pop(source, None)

                config["filenames"] = filenames

                self.approved_settings = config
                self.approved_observations = {
                    source: preview_info,
                }

                self.preferences.setValue(
                    "settings",
                    json.dumps({
                        key: config[key] for key in CONTACT_DEFAULTS
                    }),
                )

            except Exception as exc:
                QMessageBox.warning(
                    self, "Contact sheet settings unavailable", str(exc)
                )
                return

            self.accept()

        def done(self, result):
            self.preview_prefetch.shutdown()
            self.preview.shutdown()
            self.preferences.setValue("geometry", self.saveGeometry())
            self.preferences.setValue(
                "splitter", self.settings_splitter.saveState()
            )
            self.preferences.setValue(
                "previewSplitter",
                self.preview_splitter.saveState(),
            )
            super().done(result)

    globals().update(
        ContactFrameWorker=ContactFrameWorker,
        ContactPreview=ContactPreview,
        _ContactPreload=_ContactPreload,
        ContactPreviewPrefetch=ContactPreviewPrefetch,
        VideoContactDesigner=VideoContactDesigner,
        _contact_frame_cache=_contact_frame_cache,
        QPainter=QPainter,
        QImage=QImage,
        QColor=QColor,
        QRectF=QRectF,
        Qt=Qt,
    )
    _QT_CLASSES_LOADED = True


def __getattr__(name):
    if name in _QT_CLASS_NAMES:
        _load_qt_classes()
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
