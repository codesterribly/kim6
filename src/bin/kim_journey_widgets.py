"""Specialized native Image Journey Map presentation widgets."""

from bisect import bisect_left
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, Signal, QPointF, QRectF
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import QWidget, QSizePolicy

from kim_journey import capture_activity, elevation_display_bins
from kim_location_ui import height, distance


class ElevationProfile(QWidget):
    """Display recorded GPX elevations without inventing missing fixes."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.segments = ()
        self.units = "metric"
        self.geometry = None

        self.setMinimumHeight(110)
        self.setMaximumHeight(160)
        self.setAccessibleName("Recorded GPX elevation profile")

    def set_track(self, segments, units, prepared=None):
        self.segments = tuple(segments)
        self.units = units

        self.geometry = (
            prepared
            if prepared is not None
            else elevation_display_bins(
                self.segments, 1024
            )
        )

        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()

        painter.fillRect(
            self.rect(), palette.brush(QPalette.Base)
        )
        painter.setPen(palette.color(QPalette.Text))

        plot = QRectF(
            12, 20,
            max(1, self.width() - 24),
            max(1, self.height() - 52),
        )

        if self.geometry is None:
            painter.drawText(
                self.rect(), Qt.AlignCenter,
                "No recorded elevation data",
            )
            return

        total_distance, bins = self.geometry

        if not bins:
            painter.drawText(
                self.rect(), Qt.AlignCenter,
                "No recorded elevation data",
            )
            return

        low = min(row[1] for row in bins)
        high = max(row[2] for row in bins)
        span = max(1, high - low)

        def y(altitude):
            return (
                plot.bottom()
                - plot.height() * (altitude - low) / span
            )

        painter.setPen(
            QPen(palette.color(QPalette.Highlight), 2)
        )

        previous = None

        for column, minimum, maximum, altitude, seconds, connected in bins:
            x = plot.left() + column / 1023 * plot.width()

            painter.drawLine(
                QPointF(x, y(minimum)),
                QPointF(x, y(maximum)),
            )

            current = QPointF(x, y(altitude))

            painter.drawEllipse(current, 1.5, 1.5)

            if (
                previous is not None
                and connected
                and column - previous[0] <= 1
            ):
                painter.drawLine(previous[1], current)

            previous = (column, current)

        painter.setPen(palette.color(QPalette.Text))

        painter.drawText(
            QRectF(12, 0, plot.width(), 18),
            Qt.AlignLeft | Qt.AlignVCenter,
            "Elevation: "
            + height(low, self.units)
            + " to "
            + height(high, self.units),
        )

        painter.drawText(
            QRectF(
                12, plot.bottom() + 5, plot.width(), 22
            ),
            Qt.AlignLeft | Qt.AlignVCenter,
            "0",
        )

        painter.drawText(
            QRectF(
                12, plot.bottom() + 5, plot.width(), 22
            ),
            Qt.AlignRight | Qt.AlignVCenter,
            distance(total_distance, self.units),
        )


class CaptureTimeline(QWidget):
    """Capture activity plotted against elapsed calendar time."""

    capture_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.coordinates = ()
        self.histogram = ()
        self.session_starts = ()
        self.selected = None

        self.setMinimumHeight(100)
        self.setMaximumHeight(140)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Capture activity timeline")
        self.setToolTip(
            "Click to select a capture. Use the arrow keys "
            "to move between images."
        )

    def set_captures(self, coordinates, session_starts=()):
        self.session_starts = tuple(session_starts)
        self.coordinates = tuple(coordinates)
        self.histogram = capture_activity(
            self.coordinates, bins=60
        )
        self.selected = None
        self.update()

    def set_selected(self, index):
        self.selected = index
        self.update()

    def plot_rect(self):
        return QRectF(
            12, 8,
            max(1, self.width() - 24),
            max(1, self.height() - 36),
        )

    def capture_x(self, seconds):
        plot = self.plot_rect()
        first = self.coordinates[0]
        last = self.coordinates[-1]

        if first == last:
            return plot.center().x()

        return (
            plot.left()
            + plot.width() * (seconds - first) / (last - first)
        )

    @staticmethod
    def date_label(seconds):
        try:
            value = datetime(1970, 1, 1) + timedelta(
                seconds=seconds
            )
            return value.strftime("%b %d, %Y")
        except (OverflowError, ValueError):
            return "Date unavailable"

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()

        painter.fillRect(
            self.rect(), palette.brush(QPalette.Base)
        )

        painter.setPen(palette.color(QPalette.Text))

        if not self.coordinates:
            painter.drawText(
                self.rect(), Qt.AlignCenter,
                "No captures in this timeline",
            )
            return

        plot = self.plot_rect()

        if self.coordinates[0] == self.coordinates[-1]:
            painter.fillRect(
                QRectF(
                    plot.center().x() - 3,
                    plot.top(), 6, plot.height(),
                ),
                palette.brush(QPalette.Highlight),
            )

        else:
            width = plot.width() / len(self.histogram)
            maximum = max(self.histogram)

            for index, count in enumerate(self.histogram):
                if not count:
                    continue

                bar_height = plot.height() * count / maximum

                painter.fillRect(
                    QRectF(
                        plot.left() + index * width + 1,
                        plot.bottom() - bar_height,
                        max(1, width - 2),
                        bar_height,
                    ),
                    palette.brush(QPalette.Highlight),
                )

        painter.setPen(
            QPen(palette.color(QPalette.Mid), 1, Qt.DashLine)
        )

        # Multiple boundaries falling in the same display
        # column are represented by one indicator.
        columns = {
            round(self.capture_x(seconds))
            for seconds in self.session_starts
        }

        for x in columns:
            painter.drawLine(
                QPointF(x, plot.top()),
                QPointF(x, plot.bottom()),
            )

        painter.setPen(palette.color(QPalette.Mid))
        painter.drawLine(
            plot.bottomLeft(), plot.bottomRight()
        )

        if (
            self.selected is not None
            and 0 <= self.selected < len(self.coordinates)
        ):
            x = self.capture_x(
                self.coordinates[self.selected]
            )

            painter.setPen(
                QPen(palette.color(QPalette.Text), 2)
            )

            painter.drawLine(
                QPointF(x, plot.top()),
                QPointF(x, plot.bottom() + 4),
            )

        painter.setPen(palette.color(QPalette.Text))

        labels = QRectF(
            plot.left(), plot.bottom() + 5,
            plot.width(), 22,
        )

        first = self.date_label(self.coordinates[0])
        last = self.date_label(self.coordinates[-1])

        if first == last:
            painter.drawText(
                labels, Qt.AlignCenter, first
            )

        else:
            painter.drawText(
                labels,
                Qt.AlignLeft | Qt.AlignVCenter,
                first,
            )
            painter.drawText(
                labels,
                Qt.AlignRight | Qt.AlignVCenter,
                last,
            )

    def select_at(self, position):
        if not self.coordinates:
            return

        plot = self.plot_rect()

        fraction = max(
            0, min(
                1,
                (position.x() - plot.left()) / plot.width(),
            )
        )

        seconds = (
            self.coordinates[0]
            + fraction * (
                self.coordinates[-1] - self.coordinates[0]
            )
        )

        index = bisect_left(self.coordinates, seconds)

        if index >= len(self.coordinates):
            index = len(self.coordinates) - 1

        elif index > 0:
            if (
                abs(self.coordinates[index - 1] - seconds)
                <= abs(self.coordinates[index] - seconds)
            ):
                index -= 1

        self.capture_selected.emit(index)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus()
            self.select_at(event.position())

    def keyPressEvent(self, event):
        if not self.coordinates:
            return super().keyPressEvent(event)

        index = self.selected

        if event.key() == Qt.Key_Home:
            index = 0
        elif event.key() == Qt.Key_End:
            index = len(self.coordinates) - 1
        elif event.key() == Qt.Key_Left:
            index = max(0, (index or 0) - 1)
        elif event.key() == Qt.Key_Right:
            index = min(
                len(self.coordinates) - 1,
                0 if index is None else index + 1,
            )
        else:
            return super().keyPressEvent(event)

        self.capture_selected.emit(index)
        event.accept()
