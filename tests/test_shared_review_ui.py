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

    def test_shared_review_accessibility_and_keyboard_defaults(self):
        from PySide6.QtWidgets import QTableWidget
        from kim_review_ui import (
            DestinationControls,
            configure_image_review_table,
            grouped_image_review_details,
            review_buttons,
        )

        # Table Tab navigation must not trap focus inside read-only cells.
        table = self._track(QTableWidget(1, 3))
        configure_image_review_table(table, 'TestReviewColumnsA75', [120, 120, 80], (2,))
        self.assertFalse(table.tabKeyNavigation())
        self.assertEqual(table.accessibleName(), 'Review changes')

        custom = self._track(QTableWidget(1, 2))
        custom.setAccessibleName('Reviewed video outputs')
        configure_image_review_table(custom, 'TestReviewColumnsA75Custom', [120, 80], (1,))
        self.assertEqual(custom.accessibleName(), 'Reviewed video outputs')
        self.assertFalse(custom.tabKeyNavigation())

        # Shared destination controls expose accessible names/descriptions.
        dest = self._track(DestinationControls(
            str(self.root), str(self.root), 'Choose destination', allow_beside=True
        ))
        self.assertEqual(dest.entry.accessibleName(), 'Destination directory')
        self.assertEqual(dest.feedback.accessibleName(), 'Destination status')
        self.assertTrue(dest.choose.accessibleDescription())
        self.assertTrue(dest.beside.accessibleDescription())
        self.assertFalse(dest.choose.autoDefault())
        self.assertFalse(dest.beside.autoDefault())

        # Shared review buttons preserve QDialogButtonBox roles and describe actions.
        row = QHBoxLayout()
        apply_btn, box, back_btn = review_buttons(row, lambda: None, lambda: None, back=lambda: None)
        self.assertFalse(back_btn.autoDefault())
        self.assertTrue(back_btn.accessibleDescription())
        self.assertTrue(apply_btn.accessibleDescription())
        self.assertTrue(box.button(QDialogButtonBox.Cancel).accessibleDescription())

        # Warnings and blocked items are explicit plain text, never color-only.
        details = grouped_image_review_details([
            {'source': '/a.jpg', 'status': 'Blocked', 'reasons': ['Unsupported format']},
            {'source': '/b.jpg', 'status': 'Ready', 'target': '/out/b.jpg', 'warnings': ['Metadata may change']},
        ])
        self.assertIn('BLOCKED (1)', details)
        self.assertIn('Unsupported format', details)
        self.assertIn('READY (1)', details)
        self.assertIn('PRESERVATION WARNINGS', details)
        self.assertIn('Metadata may change', details)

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


class Assignment127IntegrationRegressionTests(unittest.TestCase):
    """Focused structural regression coverage for Assignments 113–118."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_destination_lifecycle_sync_directory_clears_stale_state(self):
        from pathlib import Path
        from PySide6.QtWidgets import QDialog
        from kim_review_ui import DestinationControls, DestinationReviewLifecycle

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            dir_a = root / "a"
            dir_b = root / "b"
            dir_a.mkdir()
            dir_b.mkdir()
            parent = QDialog()
            self.addCleanup(parent.deleteLater)
            controls = DestinationControls(str(dir_a), str(root), "Choose", parent=parent)
            lifecycle = DestinationReviewLifecycle(
                controls, parent,
                invalidate=lambda: None,
                replan=lambda _d: True,
                unchanged=lambda: True,
            )
            lifecycle.dirty = True
            lifecycle._last_failed = True
            lifecycle.sync_directory(str(dir_b))
            self.assertFalse(lifecycle.timer.isActive())
            self.assertEqual(lifecycle.directory, str(dir_b))
            self.assertFalse(lifecycle.dirty)
            self.assertFalse(lifecycle._last_failed)
            lifecycle.close()

    def test_grouped_image_review_details_bounds_samples_and_keeps_exact_counts(self):
        from kim_review_ui import grouped_image_review_details

        records = [
            {
                "source": f"/tmp/src/img_{i:04d}.jpg",
                "target": f"/tmp/out/img_{i:04d}.jpg",
                "status": "Partial",
                "reasons": ("Standard JPEG fallback",),
                "warnings": ("HDR gain map omitted",),
            }
            for i in range(250)
        ]
        text = grouped_image_review_details(records, max_samples_per_group=5)
        self.assertIn("PARTIAL (250)", text)
        self.assertIn("Standard JPEG fallback (250)", text)
        self.assertIn("HDR gain map omitted (250)", text)
        self.assertIn("and 245 more", text)
        self.assertIn("/tmp/src/img_0004.jpg", text)
        self.assertNotIn("/tmp/src/img_0005.jpg", text)

    def test_adaptive_columns_status_floor_on_qtableview(self):
        from PySide6.QtCore import QAbstractTableModel, QModelIndex
        from PySide6.QtWidgets import QTableView
        from kim_review_ui import configure_image_review_table

        class Model(QAbstractTableModel):
            headers = ("Original", "Original dimensions", "Planned dimensions", "Status")

            def rowCount(self, parent=QModelIndex()):
                return 3

            def columnCount(self, parent=QModelIndex()):
                return len(self.headers)

            def headerData(self, section, orientation, role=Qt.DisplayRole):
                if orientation == Qt.Horizontal and role == Qt.DisplayRole:
                    return self.headers[section]
                return None

            def data(self, index, role=Qt.DisplayRole):
                return "Blocked" if role == Qt.DisplayRole and index.column() == 3 else None

        view = QTableView()
        self.addCleanup(view.deleteLater)
        view.setModel(Model())
        settings_name = "Test127StatusFloorView"
        QSettings("KIMng", settings_name).clear()
        configure_image_review_table(view, settings_name, [360, 120, 120, 90], compact_columns=(1, 2, 3))
        mins = view._adaptive_columns.minimum_widths()
        blocked_w = view.horizontalHeader().fontMetrics().horizontalAdvance("Blocked")
        self.assertGreaterEqual(mins[3], blocked_w + 16)
        QSettings("KIMng", settings_name).clear()

    def test_video_omission_warning_mixed_copy_and_reencode_does_not_promise_unchanged(self):
        from kim_video_process import video_omission_warning

        mixed = [
            {"status": "change", "mode": "mute", "encoder": "copy", "omitted_streams": [{"codec_type": "data"}]},
            {"status": "change", "mode": "convert", "encoder": "libx264", "omitted_streams": [{"codec_type": "data"}]},
        ]
        msg = video_omission_warning(mixed)
        self.assertIn("2 videos will omit auxiliary streams", msg)
        self.assertNotIn("Video quality will remain unchanged.", msg)

        all_copy = [
            {"status": "change", "mode": "mute", "encoder": "copy", "omitted_streams": [{"codec_type": "data"}]},
        ]
        msg_copy = video_omission_warning(all_copy)
        self.assertIn("Video quality will remain unchanged.", msg_copy)

    def test_read_setting_equivalence_and_fail_closed(self):
        from pathlib import Path
        from kim_settings_file import load_settings, read_setting

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            missing = root / "missing.conf"
            self.assertEqual(read_setting("KIM_LOCATION_UNITS", "system", path=missing), "system")

            dup = root / "dup.conf"
            dup.write_text("KIM_SETTINGS_SCHEMA=1\nKIM_LOCATION_UNITS=imperial\nKIM_LOCATION_UNITS=invalid\n")
            self.assertEqual(
                read_setting("KIM_LOCATION_UNITS", "system", path=dup),
                load_settings(dup)["KIM_LOCATION_UNITS"],
            )
            self.assertEqual(read_setting("KIM_LOCATION_UNITS", "system", path=dup), "imperial")

            bad = root / "bad.conf"
            bad.write_text("KIM_SETTINGS_SCHEMA=99\nKIM_LOCATION_UNITS=metric\n")
            with self.assertRaises(ValueError):
                read_setting("KIM_LOCATION_UNITS", "system", path=bad)

            sym = root / "sym.conf"
            sym.symlink_to(dup)
            with self.assertRaises(OSError):
                read_setting("KIM_LOCATION_UNITS", "system", path=sym)

    def test_thumbnail_scheduler_bounds_retention_and_rebinds_on_scroll(self):
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QVBoxLayout
        from kim_review_ui import InventoryThumbnailScheduler

        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        table = QTableWidget(200, 1, parent)
        QVBoxLayout(parent).addWidget(table)
        for row in range(200):
            item = QTableWidgetItem(f"img_{row:03d}.jpg")
            item.setData(Qt.UserRole, f"img_{row:03d}.jpg")
            table.setItem(row, 0, item)
        parent.resize(400, 200)
        parent.show()

        scheduler = InventoryThumbnailScheduler(
            table, parent,
            render_fn=lambda k, _p: k,
            apply_fn=lambda _k, _item, _v, _e: True,
        )
        self.addCleanup(scheduler.shutdown)
        for row in range(200):
            scheduler.bind_item(f"img_{row:03d}.jpg", table.item(row, 0))

        scheduler.pause()
        scheduler._paused = False
        scheduler._timer.setInterval(60000)
        scheduler.schedule()
        self.assertLess(len(scheduler._items_by_key), 40)

        # Scrolling to the bottom rebinds newly visible rows automatically.
        table.scrollToBottom()
        QApplication.processEvents()
        scheduler.schedule()
        self.assertIn("img_199.jpg", scheduler._items_by_key)
        self.assertLess(len(scheduler._items_by_key), 40)

        # Scrolling back to top rebinds row 0 cleanly.
        table.scrollToTop()
        QApplication.processEvents()
        scheduler.schedule()
        self.assertIn("img_000.jpg", scheduler._items_by_key)
        self.assertLess(len(scheduler._items_by_key), 40)
