"""Opt-in GUI lifecycle measurements without private widget contents."""

import time

from PySide6.QtCore import QObject, QEvent, QTimer

from kim_trace import milestone, record_dialog_interval, record_interval
from PySide6.QtWidgets import QDialog, QMainWindow, QWidget


class GuiTraceObserver(QObject):

    def __init__(self, application, entry_started):
        super().__init__(application)

        self.entry_started = entry_started
        self.first_show = False
        self.first_paint = False

        self.pending = {}
        self.observed = set()
        self.dialog_open = {}

        self.last_tick = time.perf_counter_ns()
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.check_event_loop)

        record_interval(
            "gui.application_ready", entry_started
        )

        application.installEventFilter(self)
        application.aboutToQuit.connect(self.flush_open_dialogs)
        self.timer.start()

    def flush_open_dialogs(self):
        now = time.perf_counter_ns()
        pending_dialogs = list(self.dialog_open.values())
        self.dialog_open.clear()
        for opened in pending_dialogs:
            record_dialog_interval(opened, now)

    def check_event_loop(self):
        now = time.perf_counter_ns()
        elapsed = now - self.last_tick

        # Record delays of at least 250 ms beyond the
        # normal 100 ms sampling interval.
        if elapsed >= 350_000_000:
            record_interval(
                "gui.event_loop_stall",
                self.last_tick + 100_000_000,
            )

        self.last_tick = now

    def eventFilter(self, watched, event):
        kind = event.type()

        if kind not in (
            QEvent.Type.Show,
            QEvent.Type.Hide,
            QEvent.Type.Paint,
            QEvent.Type.Destroy,
            QEvent.Type.EnabledChange,
        ):
            return False

        if not isinstance(watched, QWidget):
            return False

        if (
            kind in (QEvent.Type.Show, QEvent.Type.EnabledChange)
            and watched.property("_kimng_review_apply")
            and watched.isEnabled()
            and (kind == QEvent.Type.Show or watched.isVisible())
        ):
            milestone("gui.first_review_actionable")

        if kind == QEvent.Type.EnabledChange:
            return False

        if not watched.isWindow():
            return False

        key = id(watched)

        if kind == QEvent.Type.Destroy:
            self.pending.pop(key, None)
            self.observed.discard(key)
            opened = self.dialog_open.pop(key, None)
            if opened is not None:
                record_dialog_interval(opened)
            return False

        if kind == QEvent.Type.Hide:
            opened = self.dialog_open.pop(key, None)
            if opened is not None:
                record_dialog_interval(opened)
            return False

        if kind == QEvent.Type.Show:
            if (
                isinstance(watched, (QDialog, QMainWindow))
                and key not in self.dialog_open
                and len(self.dialog_open) < 1024
            ):
                self.dialog_open[key] = time.perf_counter_ns()
            if not self.first_show:
                self.first_show = True

                record_interval(
                    "gui.first_window_shown",
                    self.entry_started,
                )

            if (
                key not in self.pending
                and key not in self.observed
                and len(self.pending) + len(self.observed) < 1024
            ):
                self.pending[key] = time.perf_counter_ns()

        elif kind == QEvent.Type.Paint:
            started = self.pending.pop(key, None)

            if started is not None:
                self.observed.add(key)

                record_interval(
                    "gui.window_first_paint", started
                )

            if not self.first_paint:
                self.first_paint = True

                record_interval(
                    "gui.first_window_paint",
                    self.entry_started,
                )

        return False


def install_gui_trace(application, entry_started):
    """Attach exactly one observer to the application's lifetime."""

    if getattr(application, "_kimng_trace_observer", None):
        return

    observer = GuiTraceObserver(
        application, entry_started
    )

    application._kimng_trace_observer = observer
