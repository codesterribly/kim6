"""Size, destination, and navigation contracts for shared review controls."""
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QPoint, QSettings, QSize, Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QSplitter, QWidget

from kim_review_ui import restore_review_geometry, restore_splitter


class SharedReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = QSettings(str(self.root / 'review.ini'), QSettings.IniFormat)
        self._widgets = []
        self.addCleanup(self._cleanup_widgets)

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def _cleanup_widgets(self):
        from PySide6.QtCore import QEvent
        for widget in reversed(self._widgets):
            widget.close()
            widget.deleteLater()
        self._widgets.clear()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_legacy_geometry_restores_size_only_and_bounds_oversized_window(self):
        saved = self._track(QDialog())
        saved.setGeometry(6500, -950, 720, 510)
        self.settings.setValue('geometry', saved.saveGeometry())
        review = self._track(QDialog())
        review.move(24, 55)
        restore_review_geometry(review, self.settings, (640, 400))
        self.assertEqual(review.pos(), QPoint(24, 55))
        available = review.screen().availableGeometry()
        self.assertEqual(review.size(), QSize(min(720, available.width() - 24),
                                               min(510, available.height() - 40)))
        self.settings.setValue('geometry', QSize(6400, 5100))
        restore_review_geometry(review, self.settings, (640, 400))
        self.assertEqual(review.pos(), QPoint(24, 55))
        self.assertLess(review.width(), available.width())
        self.assertLess(review.height(), available.height())

    def test_splitter_restores_valid_proportions_and_rejects_invalid_values(self):
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(QWidget())
        splitter.addWidget(QWidget())
        splitter.resize(600, 100)
        self.settings.setValue('splitter', [25, 75])
        restore_splitter(splitter, self.settings, 'splitter', [40, 60])
        first, second = splitter.sizes()
        self.assertAlmostEqual(first / (first + second), .25, delta=.02)
        self.settings.setValue('splitter', [0, 75])
        restore_splitter(splitter, self.settings, 'splitter', [40, 60])
        first, second = splitter.sizes()
        self.assertAlmostEqual(first / (first + second), .40, delta=.02)

    def test_shared_destination_resolves_directory_aliases(self):
        from kim_destination import validate_shared_directory

        directory = self.root / 'working'
        directory.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(directory, target_is_directory=True)

        nested_alias = self.root / 'nested-alias'
        nested_alias.symlink_to(alias, target_is_directory=True)

        child = directory / 'child'
        child.mkdir()

        self.assertEqual(validate_shared_directory(''), '')

        for value, expected in (
            (directory, directory),
            (alias, directory),
            (nested_alias, directory),
            (alias / 'child', child),
            (nested_alias / 'child', child),
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    validate_shared_directory(str(value)),
                    str(expected.resolve())
                )

    def test_shared_destination_rejects_unsafe_paths(self):
        from kim_destination import validate_shared_directory

        file = self.root / 'file'
        file.write_text('not a directory')

        file_alias = self.root / 'file-alias'
        file_alias.symlink_to(file)

        broken = self.root / 'broken'
        broken.symlink_to(self.root / 'missing')

        loop = self.root / 'loop'
        loop.symlink_to(loop)

        newline = self.root / 'line\nbreak'
        newline.mkdir()

        for forbidden in (
            'relative',
            str(self.root / 'missing'),
            str(file),
            str(file_alias),
            str(broken),
            str(loop),
            str(newline),
        ):
            with self.subTest(forbidden=forbidden):
                with self.assertRaises(ValueError):
                    validate_shared_directory(forbidden)

    def test_destination_alias_cannot_redirect_canonical_selection(self):
        from kim_destination import validate_shared_directory

        first = self.root / 'first'
        second = self.root / 'second'
        first.mkdir()
        second.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(first, target_is_directory=True)

        selected = validate_shared_directory(str(alias))

        alias.unlink()
        alias.symlink_to(second, target_is_directory=True)

        self.assertEqual(selected, str(first.resolve()))
        self.assertEqual(
            validate_shared_directory(str(alias)),
            str(second.resolve())
        )

    def test_destination_controls_submit_canonical_alias(self):
        from kim_review_ui import DestinationControls

        directory = self.root / 'working'
        directory.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(directory, target_is_directory=True)

        control = DestinationControls(
            '', str(self.root), 'Choose destination'
        )

        submitted = []
        control.submitted.connect(submitted.append)
        control.entry.setText(str(alias))
        control.submit()

        self.assertEqual(
            submitted, [str(directory.resolve())]
        )


    def test_destination_controls_preserve_requested_alias(self):
        from kim_review_ui import DestinationControls

        real = self.root / 'working'
        real.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(real, target_is_directory=True)

        control = DestinationControls(
            '', str(self.root), 'Choose destination',
            preserve_alias=True
        )

        submitted = []
        control.submitted.connect(submitted.append)
        control.entry.setText(str(alias))
        control.entry.setCursorPosition(5)

        control.submit()

        self.assertEqual(submitted, [str(alias)])

        control.set_current(submitted[0])

        self.assertEqual(control.entry.text(), str(alias))
        self.assertEqual(control.entry.cursorPosition(), 5)

    def test_destination_controls_signal_valid_directory_then_beside(self):
        from kim_review_ui import DestinationControls

        control = DestinationControls('', str(self.root), 'Choose destination')
        changes = []
        control.submitted.connect(changes.append)
        self.assertEqual(control.entry.text(), '')
        self.assertEqual(control.entry.placeholderText(), '')
        control.entry.setText(str(self.root / 'missing'))
        control.submit()
        self.assertEqual(changes, [])
        self.assertIn('existing writable', control.feedback.text())
        control.entry.setText(str(self.root))
        control.submit()
        self.assertEqual(changes, [str(self.root)])
        control.set_current(str(self.root))
        control.beside.click()
        self.assertEqual(changes, [str(self.root), ''])

    def test_destination_controls_keep_compact_two_row_layout(self):
        from kim_review_ui import DestinationControls

        control = DestinationControls('', str(self.root), 'Choose destination')
        layout = control.layout()

        self.assertEqual(layout.count(), 2)

        summary_row = layout.itemAt(0).layout()
        path_row = layout.itemAt(1).layout()

        self.assertIs(summary_row.itemAt(0).widget(), control.feedback)
        self.assertEqual(summary_row.count(), 1)
        self.assertIs(path_row.itemAt(0).widget(), control.entry)
        self.assertIs(path_row.itemAt(1).widget(), control.choose)
        self.assertIs(path_row.itemAt(2).widget(), control.beside)

        self.assertEqual(control.feedback.text(), 'Destination: Beside each source')
        self.assertEqual(control.entry.text(), '')
        self.assertFalse(control.beside.isHidden())
        self.assertFalse(control.beside.isEnabled())

        control.set_current(str(self.root))

        self.assertEqual(control.feedback.text(), 'Destination:')
        self.assertEqual(control.entry.text(), str(self.root))
        self.assertFalse(control.beside.isHidden())
        self.assertTrue(control.beside.isEnabled())

        control.set_current('')

        self.assertEqual(control.feedback.text(), 'Destination: Beside each source')
        self.assertEqual(control.entry.text(), '')
        self.assertFalse(control.beside.isHidden())
        self.assertFalse(control.beside.isEnabled())

    def test_output_policy_radio_override_and_lock(self):
        from kim_review_ui import (
            OutputPolicyChoice, configure_output_policy_radios,
        )

        for default in ("create", "overwrite"):
            other = "overwrite" if default == "create" else "create"

            for locked in (False, True):
                with self.subTest(default=default, locked=locked):
                    choice = self._track(OutputPolicyChoice())
                    selected = configure_output_policy_radios(
                        choice.create, choice.overwrite,
                        preferences=(default, locked),
                    )
                    self.assertEqual(selected, default)
                    self.assertEqual(choice.value(), default)

                    other_button = (
                        choice.overwrite if other == "overwrite"
                        else choice.create
                    )
                    other_button.click()
                    self.assertEqual(
                        choice.value(), default if locked else other
                    )

                    selected = configure_output_policy_radios(
                        choice.create, choice.overwrite,
                        preferred=other,
                        preferences=(default, locked),
                    )
                    self.assertEqual(
                        selected, default if locked else other
                    )
                    choice.close()

    def test_review_buttons_use_native_roles_and_distinct_callbacks(self):
        from kim_review_ui import review_buttons

        dialog = self._track(QDialog())
        layout = QHBoxLayout(dialog)
        triggered = []
        apply, box, back = review_buttons(layout, lambda: triggered.append('apply'),
                                          lambda: triggered.append('cancel'),
                                          back=lambda: triggered.append('back'))
        self.assertEqual(apply.text(), 'Apply Changes')
        self.assertEqual(box.buttonRole(apply), QDialogButtonBox.AcceptRole)
        self.assertEqual(box.buttonRole(box.button(QDialogButtonBox.Cancel)), QDialogButtonBox.RejectRole)
        self.assertEqual(layout.itemAt(0).widget(), back)
        self.assertFalse(back.autoDefault())
        for button in (back, box.button(QDialogButtonBox.Cancel), apply):
            self.assertFalse(button.icon().isNull())
            button.click()
        self.assertEqual(triggered, ['back', 'cancel', 'apply'])

    def test_workflow_icons_recognize_native_mnemonics(self):
        from kim_dialog_buttons import button_kind, style_button, style_button_box
        from PySide6.QtWidgets import QPushButton

        self.assertEqual(button_kind('&Cancel'), 'cancel')
        self.assertEqual(button_kind('&Apply Changes'), 'apply')
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        cancel = box.button(QDialogButtonBox.Cancel)
        cancel.setText('&Cancel')
        style_button_box(box, workflow_colors=True)
        reference = QPushButton()
        style_button(reference, 'cancel', workflow_colors=True)
        self.assertEqual(cancel.icon().pixmap(16, 16).toImage(),
                         reference.icon().pixmap(16, 16).toImage())


class AcknowledgedBatchWorkerTests(unittest.TestCase):
    def test_10000_item_paused_gui_bounds_outstanding_batches_to_one(self):
        import time
        from kim_review_ui import AcknowledgedBatchWorker

        app = QApplication.instance() or QApplication([])

        class Producer(AcknowledgedBatchWorker):
            def run(self):
                self.emit_batches(range(10000), batch_size=16, flush_interval=0.025)

        worker = Producer()
        self.addCleanup(worker.wait)
        self.addCleanup(worker.requestInterruption)
        received = []
        max_batch = [0]

        def on_batch(batch):
            received.append(batch)
            max_batch[0] = max(max_batch[0], len(batch))
            # Deliberately do NOT acknowledge yet so we verify backpressure.

        worker.batch_ready.connect(on_batch)
        worker.start()
        deadline = time.monotonic() + 2.0
        while not received and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        time.sleep(0.08)
        app.processEvents()

        # Producer must stay blocked after exactly 1 bounded batch.
        self.assertEqual(len(received), 1)
        self.assertLessEqual(max_batch[0], 16)
        # The production cancellation path interrupts an acknowledgment wait.
        t0 = time.monotonic()
        worker.requestInterruption()
        self.assertTrue(worker.wait(2000))
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertFalse(worker.isRunning())

    def test_complete_delivery_preserves_order_and_item_count(self):
        import time
        from kim_review_ui import AcknowledgedBatchWorker

        app = QApplication.instance() or QApplication([])

        class Producer(AcknowledgedBatchWorker):
            def run(self):
                self.emit_batches(range(200), batch_size=16, flush_interval=0.025)

        worker = Producer()
        self.addCleanup(worker.wait)
        self.addCleanup(worker.requestInterruption)
        collected = []

        def on_batch(batch):
            try:
                collected.extend(batch)
            finally:
                worker.acknowledge_batch()

        worker.batch_ready.connect(on_batch)
        worker.start()
        deadline = time.monotonic() + 5.0
        while worker.isRunning() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        self.assertTrue(worker.wait(2000))
        app.processEvents()
        self.assertEqual(collected, list(range(200)))

    def test_cancel_wakes_acknowledgment_wait_immediately(self):
        import threading
        import time
        from kim_review_ui import AcknowledgedBatchWorker

        entered = threading.Event()

        class BlockedProducer(AcknowledgedBatchWorker):
            def __init__(self):
                super().__init__(generation=7)
                self.returned = None

            def run(self):
                entered.set()
                self.returned = self.emit_batch((1, 2, 3))

        worker = BlockedProducer()
        self.addCleanup(worker.wait)
        self.addCleanup(worker.cancel)
        self.assertEqual(worker.generation, 7)

        worker.start()
        self.assertTrue(entered.wait(1.0))
        t0 = time.monotonic()
        worker.cancel()
        self.assertTrue(worker.wait(2000))
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertFalse(worker.returned)
        self.assertTrue(worker.is_cancelled())
        self.assertLess(elapsed_ms, 15.0, f"cancel took {elapsed_ms:.2f} ms")

    def test_cancel_before_emit_and_bounded_10k_delivery(self):
        from PySide6.QtCore import Qt
        from kim_review_ui import AcknowledgedBatchWorker

        cancelled_worker = AcknowledgedBatchWorker(generation="g1")
        cancelled_worker.cancel()
        self.assertFalse(cancelled_worker.emit_batch((1,)))
        self.assertEqual(cancelled_worker.emitted_batches, 0)

        class Producer10k(AcknowledgedBatchWorker):
            def run(self):
                self.emit_batches(range(10000), batch_size=128, flush_interval=0.05)

        worker = Producer10k(generation="g2")
        self.addCleanup(worker.wait)
        self.addCleanup(worker.cancel)
        collected = []

        def on_batch(batch):
            try:
                collected.extend(batch)
            finally:
                worker.acknowledge_batch()

        worker.batch_ready.connect(on_batch, Qt.DirectConnection)
        worker.start()
        self.assertTrue(worker.wait(5000))
        self.assertEqual(collected, list(range(10000)))
        self.assertEqual(worker.max_in_flight, 1)
        self.assertEqual(worker.emitted_batches, 80)


class DestinationLifecycleEdgeCaseTests(unittest.TestCase):
    def test_failed_replan_forces_replan_on_returning_to_previous_directory(self):
        from PySide6.QtWidgets import QDialog
        from kim_review_ui import DestinationControls, DestinationReviewLifecycle

        app = QApplication.instance() or QApplication([])
        parent = QDialog()
        self.addCleanup(parent.deleteLater)
        controls = DestinationControls("", "/tmp", "Choose", parent=parent)
        events = []

        def replan(directory):
            events.append(("replan", directory))
            return directory != "/bad"

        lifecycle = DestinationReviewLifecycle(
            controls,
            parent,
            invalidate=lambda: events.append(("invalidate",)),
            replan=replan,
            unchanged=lambda: events.append(("unchanged",)),
        )

        lifecycle.submitted("/bad")
        self.assertTrue(lifecycle.dirty)
        self.assertEqual(lifecycle.directory, "")
        self.assertIn(("replan", "/bad"), events)

        events.clear()
        lifecycle.submitted("")
        self.assertIn(("replan", ""), events)
        self.assertNotIn(("unchanged",), events)
        self.assertFalse(lifecycle.dirty)

        lifecycle.close()
        events.clear()
        controls.edited.emit()
        controls.submitted.emit("/other")
        controls.validation_failed.emit("invalid")
        self.assertEqual(events, [])
        self.assertFalse(lifecycle.timer.isActive())

    def test_preserve_alias_triggers_replan_with_logical_path(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QDialog
        from kim_review_ui import DestinationControls, DestinationReviewLifecycle

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            real = root / "real"
            real.mkdir()
            alias = root / "alias"
            alias.symlink_to(real)

            parent = QDialog()
            self.addCleanup(parent.deleteLater)
            controls = DestinationControls(
                str(real), str(root), "Choose", parent=parent, preserve_alias=True,
            )
            replanned = []
            lifecycle = DestinationReviewLifecycle(
                controls,
                parent,
                invalidate=lambda: None,
                replan=lambda d: replanned.append(d) or True,
                unchanged=lambda: None,
            )
            controls.entry.setText(str(alias))
            controls.submit()
            self.assertEqual(replanned, [str(alias)])
            lifecycle.close()
