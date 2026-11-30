"""KIMng video contact sheet designer and raster compositor."""

import re
import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from kim_dialog_buttons import style_button_box

# Interactive video contact sheets share one compositor between preview
# and production. The legacy command-line renderer remains independent.

import json
import math
import os
import subprocess
import time

from PySide6.QtCore import (
    Qt, QRectF, QThread, Signal, QTimer, QSettings,
    QFile, QIODevice,
)
from PySide6.QtGui import (
    QColor, QImage, QImageReader, QImageWriter, QPainter,
    QPixmap, QIcon,
)
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QGroupBox, QHBoxLayout,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QSplitter, QWidget,
)

from kim_preview import identity
from kim_process import stop_owned_group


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


def contact_command(args, cancelled=lambda: False, own_group=True):
    if cancelled():
        raise RuntimeError("Contact sheet cancelled")

    process = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=own_group,
    )

    started = time.monotonic()

    try:
        while True:
            if cancelled():
                raise RuntimeError("Contact sheet cancelled")

            if time.monotonic() - started > 90:
                raise RuntimeError("Video inspection or extraction timed out")

            try:
                output, errors = process.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                continue

        if process.returncode:
            raise RuntimeError(
                errors.decode("utf-8", errors="replace").strip()
                or "Video processing failed"
            )

        return output

    except BaseException:
        if process.returncode is None:
            if own_group:
                stop_owned_group(process)
            else:
                process.kill()

            process.communicate()

        raise


def contact_probe(source, cancelled=lambda: False, own_group=True):
    before = contact_stamp(source)

    output = contact_command([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries",
        "format=duration,size:stream=width,height,codec_name,"
        "avg_frame_rate,duration",
        "-of", "json", "-i", str(source),
    ], cancelled, own_group)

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

    if contact_stamp(source) != before:
        raise ValueError("Video changed during inspection")

    return {
        "duration": duration,
        "width": width,
        "height": height,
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
                    cancelled=lambda: False, own_group=True):
    frames = []

    for timestamp in contact_times(config, info):
        if cancelled():
            raise RuntimeError("Contact sheet cancelled")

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
            ], cancelled, own_group)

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

        image = QImage.fromData(payload, "PNG")

        if image.isNull():
            raise ValueError(
                "Unable to decode sampled video frame at "
                + contact_time_label(timestamp)
            )

        frames.append((actual_position, image))

    if contact_stamp(source) != info["identity"]:
        raise ValueError("Video changed during frame extraction")

    return frames


def contact_compose(config, info, frames, preview=False):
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


def load_contact_config(path):
    config = json.loads(Path(path).read_text())
    return validate_contact_settings(config)


def write_contact_image(path, config, image):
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


class ContactFrameWorker(QThread):
    ready = Signal(object, object, object)
    failed = Signal(object, str)

    def __init__(self, key, source, config, parent=None):
        super().__init__(parent)
        self.key = key
        self.source = source
        self.config = dict(config)

    def run(self):
        try:
            info = contact_probe(
                self.source, self.isInterruptionRequested
            )

            frames = contact_extract(
                self.source, self.config, info, 640,
                self.isInterruptionRequested,
            )

            if not self.isInterruptionRequested():
                self.ready.emit(self.key, info, frames)

        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(self.key, str(exc))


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
        self.source = None
        self.config = None
        self.pixmap = None
        self.closing = False

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.start)

    def request(self, source, config):
        if self.closing:
            return

        self.source = str(source)
        self.config = dict(config)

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

        # Appearance changes reuse the existing frame inventory.
        if self.cache is not None and self.cache[0] == key:
            self.timer.stop()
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

        if self.cache is not None and self.cache[0] == self.key:
            self.compose()
            return

        worker = ContactFrameWorker(
            self.key, self.source, self.config, self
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
                and self.key != previous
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
                f'{len(frames)} sampled frames. '
                "Preview uses reduced-resolution source frames. "
                "Timestamp labels indicate seek positions."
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


class VideoContactDesigner(QDialog):
    def __init__(self, output, grid, fmt, sources):
        super().__init__()

        self.output = Path(output)
        self.sources = list(sources)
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

            if self.output.exists():
                previous = load_contact_config(self.output)
                config.update({
                    key: previous[key]
                    for key in CONTACT_DEFAULTS
                })

            validate_contact_settings(config)

        except (ValueError, TypeError, KeyError, OSError):
            config = dict(CONTACT_DEFAULTS)

        self.ratio = config["width"] / config["height"]

        self.setWindowTitle("KIMng - Video contact sheet")
        self.resize(1160, 780)

        outer = QVBoxLayout(self)

        outer.addWidget(QLabel(
            f"{len(sources)} selected video(s). "
            "Original videos are not modified."
        ))

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(350)

        panel = QWidget()
        left = QVBoxLayout(panel)
        scroll.setWidget(panel)
        splitter.addWidget(scroll)

        preview_panel = QWidget()
        right = QVBoxLayout(preview_panel)
        splitter.addWidget(preview_panel)
        splitter.setSizes([390, 750])

        self.source_selector = QComboBox()

        for source in sources:
            self.source_selector.addItem(Path(source).name, source)

        self.source_selector.setAccessibleName("Preview video")

        right.addWidget(QLabel("Preview video:"))
        right.addWidget(self.source_selector)

        self.preview = ContactPreview(self)
        right.addWidget(self.preview, 1)

        self.estimate = QLabel()
        self.estimate.setTextFormat(Qt.PlainText)
        self.estimate.setWordWrap(True)
        right.addWidget(self.estimate)

        def group(title):
            box = QGroupBox(title)
            form = QFormLayout(box)
            left.addWidget(box)
            return form

        def spin(form, key, label, minimum, maximum, suffix=""):
            widget = QSpinBox()
            widget.setRange(minimum, maximum)
            widget.setValue(config[key])
            widget.setSuffix(suffix)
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

        left.addStretch(1)

        destination = QLabel(
            "Destination: Beside each source\n"
            "You can change the destination during Review Changes."
        )

        destination.setWordWrap(True)
        outer.addWidget(destination)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )

        style_button_box(buttons)

        self.review_button = buttons.button(QDialogButtonBox.Ok)
        self.review_button.setText("Review Changes")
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

        self.source_selector.currentIndexChanged.connect(self.refresh)
        self.preview.changed.connect(self.review_button.setEnabled)

        geometry = self.preferences.value("geometry")

        if geometry is not None:
            self.restoreGeometry(geometry)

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
                f'{config["columns"] * config["rows"]} frames per video | '
                f'{width:,} × {height:,} px | '
                f'{width * height / 1000000:.2f} megapixels'
            )

            self.preview.request(
                self.source_selector.currentData(), config
            )

        except Exception as exc:
            self.estimate.setText(str(exc))
            self.preview.invalidate(str(exc))

    def accept_settings(self):
        try:
            config = validate_contact_settings(self.settings())

            if self.preview.cache is None:
                raise ValueError("Contact sheet preview is unavailable")

            preview_info = self.preview.cache[1]

            source = self.source_selector.currentData()

            if contact_stamp(source) != preview_info["identity"]:
                raise ValueError("Video changed; refresh the preview")

            config["sources"] = {
                path: contact_stamp(path) for path in self.sources
            }

            self.output.write_text(json.dumps(config))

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
        self.preview.shutdown()
        self.preferences.setValue("geometry", self.saveGeometry())
        super().done(result)


def contact_designer(output, grid, fmt, sources):
    if not sources:
        return 2

    app = QApplication.instance() or QApplication(sys.argv)

    dialog = VideoContactDesigner(output, grid, fmt, sources)

    try:
        return 0 if dialog.exec() == QDialog.Accepted else 130
    finally:
        dialog.preview.shutdown()


def contact_cli(arguments):
    mode = arguments[0]

    try:
        if mode == "contact-designer":
            if len(arguments) < 6 or arguments[4] != "--":
                return 2

            return contact_designer(
                arguments[1], arguments[2],
                arguments[3], arguments[5:],
            )

        config = load_contact_config(arguments[1])

        if mode == "contact-config":
            print(f'{config["columns"]}x{config["rows"]}')
            print(config["format"])
            return 0

        source = arguments[2]
        check_contact_source(config, source)

        if mode == "contact-check":
            return 0

        if mode == "contact-plan":
            info = contact_probe(source)
            start, end = contact_interval(config, info)
            width, height = contact_dimensions(config)

            print(
                f"{width}x{height}\t"
                f"{contact_time_label(start)} to "
                f"{contact_time_label(end)}\t"
                f'{config["columns"] * config["rows"]} frames; '
                f'{config["fit"]} placement; '
                "evenly spaced sampling positions."
            )
            return 0

        if mode == "contact-render":
            app = QApplication.instance() or QApplication([])

            # The shell's monitored publication runner owns the
            # renderer and its FFmpeg descendants as one group.
            info = contact_probe(source, own_group=False)

            frames = contact_extract(
                source, config, info,
                max(config["width"], config["height"]),
                own_group=False,
            )

            image = contact_compose(config, info, frames)

            check_contact_source(config, source)

            write_contact_image(arguments[3], config, image)

            check_contact_source(config, source)

            return 0

        return 2

    except Exception as exc:
        print(f"KIMng: {exc}", file=sys.stderr)
        return 1
