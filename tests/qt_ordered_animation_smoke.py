#!/usr/bin/env python3
"""Focused offscreen UI/approval smoke check. Does not encode animations/video.

Run: QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 python3 tests/qt_ordered_animation_smoke.py
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/bin'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt, QModelIndex, QEvent, QEventLoop, QTimer
from PySide6.QtGui import QColor, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication, QAbstractItemView, QDialog

import kim_create_dialog as ui


def pump_until(predicate, message, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        loop = QEventLoop()
        QTimer.singleShot(5, loop.quit)
        loop.exec()
    raise AssertionError(message)


def creation_updates_settled(dialog):
    """Wait for inspection and the coalesced readiness presentation."""
    ordered = dialog.ordered
    timer = getattr(dialog, "_creation_update_timer", None)

    return (
        not ordered._initial_admission
        and ordered.admission_worker is None
        and ordered.worker is None
        and not ordered.counts()[2]
        and (timer is None or not timer.isActive())
    )


def inspected(dialog):
    pump_until(
        lambda: creation_updates_settled(dialog),
        'Source inspection and readiness update did not settle',
    )


def close(dialog):
    dialog.close()
    pump_until(lambda: (not dialog.ordered._initial_admission and dialog.ordered.admission_worker is None and (dialog.ordered.worker is None and dialog.ordered.thumbnail_worker is None
               and not dialog.isVisible())), 'Dialog did not close cleanly')
    assert not dialog.ordered.thumbnail_timer.isActive()
    if isinstance(dialog, ui.AnimatedImageDialog):
        assert not dialog.preview_timer.isActive()





def composition_handoff(root, plan, expected):
    from kim_composition import execute_composition, verify_composition

    verify_composition(plan)

    assert [entry["source"] for entry in plan["sources"]] == list(expected)

    target = Path(plan["target"])
    assert not target.exists()

    captured = []

    class StopBeforeEncoding(Exception):
        pass

    def intercept(inputs, output):
        assert len(inputs) == len(expected)

        for prepared, original in zip(inputs, expected):
            assert Path(prepared).name == Path(original).name
            assert Path(prepared) != Path(original)
            assert Path(prepared).is_file()

        captured.extend(inputs)
        raise StopBeforeEncoding()

    try:
        execute_composition(plan, intercept)
    except StopBeforeEncoding:
        pass
    else:
        raise AssertionError("Encoder interception did not execute")

    assert len(captured) == len(expected)
    assert not target.exists()
    assert not list(root.glob(".kimng-stage.*"))




def approve_review(dialog):
    from PySide6.QtWidgets import QDialogButtonBox, QLabel

    errors = []

    def apply():
        review = QApplication.activeModalWidget()

        try:
            assert review is not None, "No active review dialog"
            assert review is not dialog, "Review dialog did not open"
            assert "Review Changes" in review.windowTitle(), review.windowTitle()

            buttons = [
                box.button(QDialogButtonBox.Ok)
                for box in review.findChildren(QDialogButtonBox)
                if box.button(QDialogButtonBox.Ok) is not None
            ]

            assert len(buttons) == 1, (
                "Unexpected approval button inventory",
                [button.text() for button in buttons],
            )

            assert buttons[0].isEnabled(), (
                "Review approval disabled",
                [
                    label.text()
                    for label in review.findChildren(QLabel)
                    if label.text()
                ],
            )

            buttons[0].click()

        except BaseException as exc:
            errors.append(exc)
            if review is not None:
                review.reject()

    QTimer.singleShot(0, apply)
    dialog.create.click()

    assert not errors, errors
    assert hasattr(dialog, "approved_composition"), (
        "Review closed without producing an approved plan"
    )


def main():
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix='.kimng-ui-smoke-', dir=ROOT) as directory:
        root = Path(directory)
        paths = []
        for name, color in [('frame 10.png', 'red'), ('frame 2.jpg', 'green'), ('frame 1.png', 'blue')]:
            path = root / name
            image = QImage(32, 24, QImage.Format_RGB32)
            image.fill(QColor(color))
            assert image.save(str(path))
            paths.append(str(path))
        originals = {path: Path(path).read_bytes() for path in paths}
        animation_result = root / 'animation-settings'
        a = ui.AnimatedImageDialog(directory, paths[:2])
        s = ui.SlideshowDialog(3, '1280x720', 25, 'black', '', paths[:2])
        for dialog in (a, s):
            dialog.show()
            inspected(dialog)
            assert dialog.ordered.counts() == (2, 0, 0), dialog.ordered.states
            assert isinstance(dialog.ordered, ui.OrderedImages)
            widget = dialog.ordered
            assert widget.images.dragDropMode() == QAbstractItemView.InternalMove
            initial = widget.ordered_paths()
            widget.images.select_path(widget.ordered_paths()[0])
            for event_type in (QEvent.KeyPress, QEvent.KeyRelease):
                app.sendEvent(widget.images, QKeyEvent(event_type, Qt.Key_Down, Qt.NoModifier))
            assert widget.ordered_paths().index(widget.images.current_path()) == 1  # keyboard selection
            widget.up_button.click()
            assert widget.ordered_paths() == initial[::-1]
            widget.down_button.click()
            assert widget.ordered_paths() == initial
            # Use the actual shared-picker caller; bypass only its modal user interaction.
            original_picker = ui.choose_images
            picker_calls = []
            def pick(*args, **kwargs):
                picker_calls.append(kwargs['title'])
                return [paths[2]]
            ui.choose_images = pick
            try:
                widget.add_button.click()
            finally:
                ui.choose_images = original_picker
            inspected(dialog)
            assert picker_calls and widget.ordered_paths() == [*initial, paths[2]]
            widget.images.select_path(widget.ordered_paths()[1])
            widget.remove_button.click()
            assert widget.ordered_paths() == [initial[0], paths[2]]
            # The view's internal drag/drop uses this model move and rowsMoved.
            model = widget.images.model()
            assert model.moveRows(QModelIndex(), 1, 1, QModelIndex(), 0)
            assert widget.ordered_paths() == [paths[2], initial[0]]
            assert all(
                widget.images.index_for_path(path).data(Qt.ToolTipRole).startswith(path)
                for path in widget.ordered_paths()
            )

        # Sequence, decoded pixels, interval changes and controls.
        a.delay.setValue(600)  # deterministic manual ticks below, no wall-clock races
        pump_until(lambda: a.sequence[0] in a.ordered.thumbnails, 'First preview did not decode')
        assert not a.canvas.image.isNull()
        assert a.sequence == tuple(a.ordered_paths())
        a.play.click()
        assert a.preview_timer.isActive() and a.frame_index == 0
        a.advance_preview()
        assert a.frame_index == 1 and a.frame_position.text() == 'Frame 2 of 2'
        pump_until(lambda: a.sequence[1] in a.ordered.thumbnails, 'Second preview did not decode')
        a.show_frame()
        expected_frame = a.animation_canvas_preview(
            a.ordered.thumbnails[a.sequence[1]],
            a.ordered.state(a.sequence[1])[2],
        )
        assert not expected_frame.isNull()
        assert a.canvas.image == expected_frame
        a.pause.click()
        assert not a.preview_timer.isActive() and a.frame_index == 1
        a.play.click()
        assert a.frame_index == 1
        a.restart.click()
        assert a.frame_index == 0 and a.preview_timer.isActive()
        a.delay.setValue(7)
        assert a.preview_timer.interval() == 70
        a.delay.setValue(0)
        assert a.preview_timer.interval() == 20 and a.delay.value() == 0
        a.delay.setValue(600)
        a.loops.setValue(0)
        for _ in range(6):
            a.advance_preview()
        assert a.preview_timer.isActive() and a.completed_cycles == 3
        a.loops.setValue(2)
        a.restart.click()
        for _ in range(4):
            a.advance_preview()
        assert not a.preview_timer.isActive() and a.completed_cycles == 2 and a.frame_index == 1
        a.play.click()
        assert a.frame_index == 0 and a.completed_cycles == 0
        a.pause.click()
        a.loops.setValue(0)
        a.restart.click()
        index = a.frame_index
        a.format.setCurrentIndex(1)
        assert a.preview_timer.isActive() and a.frame_index == index
        assert a.format.currentData() == 'apng' and a.output.text().endswith('.png')
        a.delay.setValue(0)
        assert not a.create.isEnabled()
        a.accept()
        assert not hasattr(a, "approved_composition")
        a.delay.setValue(10)
        assert a.create.isEnabled()
        a.pause.click()
        # Approve APNG, then exercise the shared composition order without encoders.
        approved_order = a.ordered_paths()
        approve_review(a)
        pump_until(lambda: not a.isVisible(), 'Approval did not close dialog')
        assert a.result() == QDialog.Accepted
        plan = a.approved_composition
        assert plan["settings"] == {
            "format": "apng",
            "delay": 10,
            "loops": 0,
            "canvas_mode": a.canvas_mode.currentData(),
        }
        assert Path(plan["target"]).suffix == ".png"
        assert [entry["source"] for entry in plan["sources"]] == list(approved_order)
        assert not a.preview_timer.isActive() and a.ordered.worker is None and a.ordered.thumbnail_worker is None
        composition_handoff(root, a.approved_composition, approved_order)

        gif_result = root / 'gif-settings'
        gif = ui.AnimatedImageDialog(directory, approved_order)
        gif.show()
        inspected(gif)
        gif.delay.setValue(0)
        assert gif.create.isEnabled()
        approve_review(gif)
        pump_until(lambda: gif.ordered.thumbnail_worker is None and not gif.isVisible(), 'GIF approval close failed')
        assert gif.approved_composition["settings"]["format"] == "gif"
        assert [
            entry["source"]
            for entry in gif.approved_composition["sources"]
        ] == list(approved_order)
        composition_handoff(root, gif.approved_composition, approved_order)

        expected_slideshow = s.ordered_paths()
        assert s.create.isEnabled()
        approve_review(s)
        pump_until(lambda: not s.isVisible(), 'Slideshow approval did not close')
        assert [
            entry["source"]
            for entry in s.approved_composition["sources"]
        ] == expected_slideshow
        composition_handoff(root, s.approved_composition, expected_slideshow)

        # One-image size, APNG count validation, and closing with active workers.
        one = ui.AnimatedImageDialog(directory, paths[:1])
        one.show()
        inspected(one)
        assert one.ordered.images.height() >= 91 and one.height() <= 760, one.height()
        one.format.setCurrentIndex(1)
        assert not one.create.isEnabled()
        one.accept()
        assert not hasattr(one, "approved_composition")
        one.play.click()
        close(one)
        small_slideshow = ui.SlideshowDialog(3, '1280x720', 25, 'black', '', paths[:1])
        small_slideshow.show()
        splitter = small_slideshow.slideshow_splitter

        assert splitter.count() == 2
        assert splitter.widget(0) is small_slideshow.ordered
        assert not splitter.childrenCollapsible()
        assert all(size > 0 for size in splitter.sizes())
        assert small_slideshow.ordered.images.height() >= 91

        original_height = small_slideshow.ordered.images.height()

        small_slideshow.resize(
            small_slideshow.width(),
            small_slideshow.height() + 100,
        )
        app.processEvents()

        assert small_slideshow.ordered.images.height() > original_height, (
            "Slideshow image list did not expand with its window",
            original_height,
            small_slideshow.ordered.images.height(),
        )
        close(small_slideshow)  # deliberately while inspection is active
        assert not hasattr(small_slideshow, "approved_composition")

        # Removed/re-added paths must not receive results belonging to old rows.
        race = ui.AnimatedImageDialog(directory, paths[:1])
        race.show()
        pump_until(lambda: not race.ordered._initial_admission and race.ordered.admission_worker is None,
                   'Initial race-test admission did not settle')
        race.ordered.images.select_path(race.ordered.ordered_paths()[0])
        race.ordered.remove_button.click()
        race.ordered.add_paths(paths[:1])
        inspected(race)
        assert race.ordered.counts() == (1, 0, 0) and race.create.isEnabled()
        close(race)

        # A concatenated PPM is a real two-frame source, without an animation encoder.
        multi_path = root / 'two-frame.ppm'
        multi_path.write_bytes(b'P6\n1 1\n255\n\xff\x00\x00P6\n1 1\n255\n\x00\x00\xff')
        multi = ui.AnimatedImageDialog(directory, [str(multi_path)])
        multi.show()
        inspected(multi)
        assert multi.create.isEnabled() and multi.ordered.states[str(multi_path)][2]['frames'] == 2
        assert 'Multi-frame source' in multi.canvas.message and multi.frame_position.text() == 'Source 1 of 1'
        multi.format.setCurrentIndex(1)
        inspected(multi)
        assert not multi.create.isEnabled() and multi.ordered.counts()[1] == 1
        multi.format.setCurrentIndex(0)
        inspected(multi)
        assert multi.create.isEnabled(), multi.summary.text()
        close(multi)

        # Publication safeguards: line breaks, links, decoder failure, source changes.
        newline_path = root / 'line\nbreak.png'
        newline_path.write_bytes(Path(paths[0]).read_bytes())
        from unittest.mock import patch
        from PySide6.QtWidgets import QMessageBox

        with patch.object(
            QMessageBox, "warning", return_value=QMessageBox.Ok
        ) as admission_warning:
            invalid = ui.AnimatedImageDialog(directory, [str(newline_path)])
            invalid.show()
            try:
                inspected(invalid)
                admission_warning.assert_called_once()
                warning_args = admission_warning.call_args.args
                assert warning_args[1] == "Image admission"
                assert warning_args[2].strip()
                assert str(newline_path) not in invalid.ordered.ordered_paths()
                assert invalid.ordered.counts() == (0, 0, 0)
                assert not invalid.create.isEnabled()
                assert not hasattr(invalid, "approved_composition")
            finally:
                close(invalid)
        changed = ui.AnimatedImageDialog(directory, paths[:1])
        changed.show()
        inspected(changed)
        # Simulate decoder failure at the current preview-cache boundary.
        with patch.object(
            changed.ordered, "preview_image", return_value=None
        ):
            changed.ordered.unavailable.add(paths[0])
            changed.ordered.preview_failure_sizes[paths[0]] = (
                changed.ordered.preview_request_size
            )
            assert changed.ordered.preview_is_unavailable(paths[0])
            changed.show_frame()
            assert 'unavailable' in changed.canvas.message, changed.canvas.message
            assert changed.create.isEnabled()
            assert changed.ordered.counts() == (1, 0, 0)

        # Simulate a mismatched inspection identity without touching a source.
        changed.ordered.states[paths[0]][2]['stamp'] = []
        changed.accept()
        inspected(changed)
        assert changed.ordered.counts() == (0, 1, 0)
        assert 'Source changed' in changed.ordered.states[paths[0]][1]
        assert not changed.create.isEnabled()
        assert not hasattr(changed, "approved_composition")
        close(changed)
        assert all(Path(path).read_bytes() == data for path, data in originals.items())
        assert not list(root.glob('*.gif')) and not list(root.glob('*.mp4'))
        assert not list(root.glob('my_animation*.png'))
        print('PASS: A–L shared ordering, preview, settings, safe ordered approval, APNG validation, clean shutdown and compact size.')
        print('PASS: shared GIF/APNG composition planning and source order; rendering intercepted, no GIF/APNG/MP4 encoded.')
    app.processEvents()


if __name__ == '__main__':
    main()
