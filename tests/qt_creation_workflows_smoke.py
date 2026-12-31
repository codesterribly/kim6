#!/usr/bin/env python3
"""Focused creation-dialog smoke check; never renders HTML, PDF or TIFF output.

QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 python3 tests/qt_creation_workflows_smoke.py
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/bin'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt, QModelIndex, QEventLoop, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QAbstractItemView

import kim_create_dialog as ui
from kim_contactsheet_dialog import ContactSheetDialog
import kim_collage_dialog
from kim_photo_selection import ImagePicker


def pump_until(predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        loop = QEventLoop()
        QTimer.singleShot(5, loop.quit)
        loop.exec()
    raise AssertionError('Dialog/worker did not settle')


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
    pump_until(lambda: creation_updates_settled(dialog))


def no_workers(dialog):
    assert not dialog.ordered._initial_admission
    assert dialog.ordered.admission_worker is None
    assert dialog.ordered.worker is None
    assert dialog.ordered.thumbnail_worker is None
    assert not dialog.ordered.thumbnail_timer.isActive()
    assert not dialog.isVisible()


def add_with_picker(dialog, path, *, cancel=False):
    """Drive the actual shared ImagePicker modal, including its close lifecycle."""
    errors = []
    pickers = []

    def select():
        try:
            picker = QApplication.activeModalWidget()
            assert isinstance(picker, ImagePicker)
            pickers.append(picker)
            assert 'Photo Collage' not in picker.windowTitle()
            picker.image_items[path].setSelected(True)
            if cancel:
                picker.reject()
            else:
                picker.add_button.click()
        except BaseException as exc:
            errors.append(exc)
            QApplication.activeModalWidget().reject()

    QTimer.singleShot(0, select)
    dialog.ordered.add_button.click()
    assert not errors, errors
    assert pickers and pickers[0].worker is None
    inspected(dialog)


def approve(dialog):
    from PySide6.QtWidgets import QDialogButtonBox, QLabel

    inspected(dialog)
    assert dialog.create.isEnabled(), dialog.status.text()

    errors = []

    def apply_review():
        review = QApplication.activeModalWidget()

        try:
            assert review is not None and review is not dialog
            assert "Review Changes" in review.windowTitle()

            buttons = [
                box.button(QDialogButtonBox.Ok)
                for box in review.findChildren(QDialogButtonBox)
                if box.button(QDialogButtonBox.Ok) is not None
            ]

            assert len(buttons) == 1
            assert buttons[0].isEnabled(), [
                label.text()
                for label in review.findChildren(QLabel)
            ]

            buttons[0].click()

        except BaseException as exc:
            errors.append(exc)
            if review is not None:
                review.reject()

    def begin_review():
        QTimer.singleShot(0, apply_review)
        dialog.create.click()

        if errors:
            dialog.reject()

    QTimer.singleShot(0, begin_review)

    assert dialog.exec() == QDialog.Accepted, errors
    assert not errors, errors

    no_workers(dialog)

    return dialog.approved_composition




def composition_handoff(root, plan, expected):
    from kim_composition import execute_composition
    from kim_process import ProcessCancelled

    target = Path(plan["target"])

    assert target.parent == root
    assert not target.exists()

    assert [
        entry["source"]
        for entry in plan["sources"]
    ] == expected

    class StopBeforeRendering(Exception):
        pass

    prepared = []

    def intercept(inputs, output):
        assert len(inputs) == len(expected)

        for snapshot, original in zip(inputs, expected):
            assert Path(snapshot).name == Path(original).name
            assert Path(snapshot) != Path(original)
            assert Path(snapshot).is_file()

        prepared.extend(inputs)
        raise StopBeforeRendering()

    try:
        execute_composition(plan, intercept)
    except StopBeforeRendering:
        pass
    else:
        raise AssertionError("Renderer was not intercepted")

    assert len(prepared) == len(expected)
    assert not target.exists()

    try:
        execute_composition(
            plan,
            intercept,
            cancelled=lambda: True,
        )
    except ProcessCancelled:
        pass
    else:
        raise AssertionError("Cancellation ignored")

    assert not target.exists()

    # Exercise a late collision against the real approved plan.
    if plan.get("output_kind") == "directory":
        target.mkdir()
        sentinel = target / "sentinel"
        sentinel.write_bytes(b"existing output")
    else:
        target.write_bytes(b"existing output")
        sentinel = target

    try:
        execute_composition(plan, intercept)
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError("Late destination collision accepted")

    assert sentinel.read_bytes() == b"existing output"

    sentinel.unlink()

    if target.is_dir():
        target.rmdir()

    assert not list(root.glob(".kimng-stage.*"))



# Geometry limits reconciled with the committed native layouts.
# Preserve original compact limits wherever the baseline meets them.
CREATION_GEOMETRY_LIMITS = {
    'gallery': {'single': 760, 'growth': 100, 'total': 749},
    'contactsheet': {'single': 760, 'growth': 100, 'total': 749},
    'print': {'single': 760, 'growth': 100, 'total': 760},
    'tiffjoin': {'single': 760, 'growth': 100, 'total': 760},
}

def main():
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix='kimng-creation-') as directory:
        root = Path(directory)
        paths = []
        for name in ('first image.png', 'é 第二 image.png', 'third.png'):
            path = root / name
            image = QImage(32, 24, QImage.Format_RGB32)
            image.fill(0xff9988)
            assert image.save(str(path))
            paths.append(str(path))
        # Two-frame GIF fixture, written directly; no output renderer is invoked.
        gif = root / 'multi frame.gif'
        frame = b'\x21\xf9\x04\x00\x0a\x00\x00\x00\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00'
        gif.write_bytes(b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff' + frame * 2 + b';')
        originals = {p: hashlib.sha256(Path(p).read_bytes()).digest() for p in [*paths, str(gif)]}
        for kind, cls in (('gallery', ui.GalleryDialog), ('contactsheet', ContactSheetDialog),
                          ('print', ui.PrintLayoutDialog), ('tiffjoin', ui.TiffJoinDialog)):
            settings = root / (kind + '.approved')
            dialog = cls(paths[:1]) if kind == 'contactsheet' else cls(directory, paths[:1])
            dialog.show()
            inspected(dialog)
            one_height = dialog.height()
            limits = CREATION_GEOMETRY_LIMITS[kind]
            assert one_height <= limits["single"], (
                kind, one_height, limits["single"]
            )
            assert dialog.ordered.images.height() > 0
            add_with_picker(dialog, paths[1], cancel=True)
            assert dialog.ordered.ordered_paths() == paths[:1]
            add_with_picker(dialog, paths[1])
            assert dialog.ordered.ordered_paths() == paths[:2]
            assert dialog.height() <= one_height + limits["growth"], (
                kind, one_height, dialog.height(), limits["growth"]
            )
            assert dialog.height() <= limits["total"], (
                kind, dialog.height(), limits["total"]
            )
            assert dialog.ordered.images.height() > 0
            dialog.ordered.images.select_path(dialog.ordered.ordered_paths()[0])
            dialog.ordered.remove_button.click()
            assert dialog.ordered.ordered_paths() == paths[1:2]
            add_with_picker(dialog, paths[0])
            assert '2 selected' in dialog.count.text()
            # Button reorder and internal Qt model move (drag/drop's order path).
            dialog.ordered.images.select_path(dialog.ordered.ordered_paths()[1])
            dialog.ordered.up_button.click()
            assert dialog.ordered.ordered_paths() == paths[:2]
            model = dialog.ordered.images.model()
            assert model.moveRows(QModelIndex(), 0, 1, QModelIndex(), 2)
            expected = [paths[1], paths[0]]
            assert dialog.ordered.ordered_paths() == expected
            if kind == 'gallery':
                assert dialog.parent_directory.text() == directory
                dialog.title.setText('A / Gallery!')
                assert dialog.folder_name.text() == 'A - Gallery'
                dialog.folder_name.setText('My Gallery')
                dialog.folder_name.textEdited.emit('My Gallery')
                dialog.title.setText('Independent title')
                assert dialog.folder_name.text() == 'My Gallery'
                (root / 'My Gallery').mkdir()
                (root / 'My Gallery' / 'sentinel').write_text('existing gallery')
                (root / 'My Gallery_1').symlink_to(root / 'missing')
                dialog.update_controls()
                assert dialog.displayed_target == str(root / 'My Gallery_2')
                assert 'Folder already exists. Proposed name: My Gallery_2' in dialog.status.text()
                # A name taken since the last preview must be reviewed again.
                (root / 'My Gallery_2').mkdir()
                dialog.accept()
                assert not hasattr(dialog, "approved_composition")
                assert dialog.displayed_target == str(root / 'My Gallery_3')
                assert (root / 'My Gallery' / 'sentinel').read_text() == 'existing gallery'
            elif kind == 'contactsheet':
                choices = {
                    'paper': ['letter', 'a4'], 'orientation': ['portrait', 'landscape'],
                    'grid': ['auto', '4x5', '3x4', '5x7'],
                    'labels': ['both', 'number', 'filename', 'none', 'capture', 'camera', 'embedded'],
                    'font_size': ['auto', 'small', 'medium', 'large'],
                    'label_placement': ['below', 'above'], 'fit': ['fit', 'fill'],
                    'background': ['white', 'black'], 'dpi': ['300', '150'],
                }
                for name, values in choices.items():
                    control = getattr(dialog, name)
                    assert [control.itemData(i) for i in range(control.count())] == values
                dialog.grid.setCurrentIndex(2)  # Fixed grid simplifies the no-render Bash intercept.
                assert dialog.heading.maxLength() == 150 and dialog.heading.text() == 'Contact Sheet'
            elif kind == 'print':
                assert [dialog.preset.itemData(i) for i in range(7)] == list('1234567')
                assert dialog.preset.currentData() == '3'
            else:
                add_with_picker(dialog, str(gif))
                assert dialog.ordered.states[str(gif)][2]['frames'] == 2
                expected.append(str(gif))
                assert dialog.ordered.images.dragDropMode() == QAbstractItemView.InternalMove
            if kind != 'gallery':
                dialog.output.setText(str(root / 'missing' / 'bad'))
                dialog.accept()
                assert not hasattr(dialog, "approved_composition") and not dialog.create.isEnabled()
                suffix = '.tiff' if kind == 'tiffjoin' else '.pdf'
                dialog.output.setText(str(root / (kind + suffix)))
            plan = approve(dialog)
            composition_handoff(root, plan, expected)
            # Closing while header/thumbnail workers may still be active reaps them.
            cancelled = (
                cls(paths)
                if kind == "contactsheet"
                else cls(directory, paths)
            )

            QTimer.singleShot(0, cancelled.reject)

            assert cancelled.exec() == 130 or cancelled.result() == QDialog.Rejected

            no_workers(cancelled)

            assert not hasattr(
                cancelled, "approved_composition"
            )

            print(
                "PASS", kind,
                "selection, actual approval, cancellation and lifecycle"
            )

        # Exercise Collage's unchanged entry point with its actual settings window.
        original_argv = sys.argv
        errors = []
        def close_collage():
            dialog = QApplication.activeModalWidget()
            try:
                assert dialog.windowTitle() == 'KIMng - Create collage'
            except BaseException as exc:
                errors.append(exc)
            dialog.reject()
        QTimer.singleShot(0, close_collage)
        assert kim_collage_dialog.collect_collage_plan(paths[:1]) is None
        assert not errors and not (root / 'collage.approved').exists()
        assert not list(root.glob('*.pdf')) and not list(root.glob('*.tiff'))
        assert not list(root.rglob('index.html'))
        for path, digest in originals.items():
            assert hashlib.sha256(Path(path).read_bytes()).digest() == digest
        print('PASS collage terminology; originals unchanged; no rendered output')
    return 0


if __name__ == '__main__':
    sys.exit(main())
