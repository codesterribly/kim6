"""Focused KDE routing and native review qualification for F05."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("KIMNG_TEST_ROOT", Path(__file__).resolve().parents[1]))


class LivePhotoRouteTests(unittest.TestCase):
    def test_menu_dispatches_explicit_pair_and_installs_all_f05_modules(self):
        source = ROOT / "src/kim_livephoto.desktop.in"
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            from render_desktop_menus import render
        finally:
            sys.path.pop(0)
        runtime = Path("/runtime with spaces")
        menu = render(source, runtime)
        self.assertIn("X-KDE-RequiredNumberOfUrls=2", menu)
        self.assertIn('Exec="/runtime with spaces/bin/kim_all" live-photo -- %F', menu)

        inventory = subprocess.check_output([
            "bash", "-c",
            'source "$1"; printf "%s\\n" "${menu_names[@]}" -- "${runtime_files[@]}"',
            "inventory", str(ROOT / "tools/install_inventory.sh"),
        ], text=True, timeout=3).splitlines()
        separator = inventory.index("--")
        menus = inventory[:separator]
        self.assertIn("kim_livephoto.desktop", menus)
        with tempfile.TemporaryDirectory() as temporary:
            subprocess.run(
                [sys.executable, "-B", str(ROOT / "tools/render_desktop_menus.py"),
                 "--runtime", str(runtime), "--output", temporary, *menus],
                check=True, capture_output=True, timeout=3,
            )
            self.assertEqual((Path(temporary) / "kim_livephoto.desktop").read_text(), menu)
        for suffix in ("", "_plan", "_stage", "_publication", "_dialog"):
            self.assertIn(f"bin/kim_live_photo{suffix}.py", inventory)

        with tempfile.TemporaryDirectory() as temporary:
            python = Path(temporary) / "python3"
            python.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            python.chmod(0o700)
            arguments = ("--", "/example/Movie clip.MOV", "/example/Still image.JPG")
            dispatched = subprocess.check_output(
                ["bash", str(ROOT / "src/bin/kim_all"), "live-photo", *arguments],
                text=True, timeout=3,
                env={**os.environ, "PATH": f"{temporary}:{os.environ['PATH']}"},
            ).splitlines()
        self.assertEqual(dispatched, ["-B", str(ROOT / "src/bin/kim_live_photo_dialog.py"),
                                      *arguments])


class LivePhotoNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from test_live_photo_plan import IDENTIFIER

        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.still = self.root / "Still & spaces.JPG"
        self.movie = self.root / "Other name.MOV"
        self.still.write_bytes(f"JPEG:{IDENTIFIER}".encode())
        self.movie.write_bytes(f"MOV:{IDENTIFIER}".encode())
        self.output = self.root / "Exports"
        self.output.mkdir()
        self.targets = tuple(self.output / f"Still & spaces-live-photo{path.suffix}"
                             for path in (self.still, self.movie))
        self.calls = []

    def run_from_selection(self, *, apply=True, before_apply=lambda: None, selection=None,
                           publication_cancel=None):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox, QLineEdit, QMessageBox
        from unittest.mock import patch

        import kim_live_photo
        from kim_live_photo_dialog import main
        from test_live_photo_plan import LivePhotoPlanTests

        seen = {}
        seen_dialogs = set()
        timer = QTimer()

        def interact():
            dialog = self.app.activeModalWidget()
            if dialog is None or dialog in seen_dialogs:
                return
            title = dialog.windowTitle()
            if isinstance(dialog, QMessageBox):
                seen_dialogs.add(dialog)
                seen["message"] = dialog.text() + "\n" + dialog.informativeText()
                dialog.accept()
            elif title.endswith("Settings"):
                seen_dialogs.add(dialog)
                for field in dialog.findChildren(QLineEdit):
                    if field.accessibleName() == "Shared destination directory":
                        field.setText(str(self.output))
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            elif (publication_cancel is not None and publication_cancel[0].is_set()
                  and hasattr(dialog, "cancel_button")):
                seen_dialogs.add(dialog)
                dialog.cancel_button.click()
                publication_cancel[1].set()
            elif title.endswith("Review Changes"):
                seen_dialogs.add(dialog)
                seen["review"] = [field.text() for field in dialog.findChildren(QLineEdit)]
                seen["before_apply"] = tuple(path.exists() for path in self.targets)
                before_apply()
                button = QDialogButtonBox.Ok if apply else QDialogButtonBox.Cancel
                dialog.findChild(QDialogButtonBox).button(button).click()

        timer.timeout.connect(interact)
        timer.start(5)
        try:
            with patch.object(kim_live_photo, "location_process",
                              side_effect=lambda *a, **kw: LivePhotoPlanTests.tool(self, *a, **kw)):
                args = selection if selection is not None else (self.movie, self.still)
                code = main(["--", *map(str, args)])
        finally:
            timer.stop()
        return code, seen

    def test_rejecting_review_never_publishes_either_resource(self):
        code, seen = self.run_from_selection(apply=False)
        self.assertEqual(code, 0)
        self.assertEqual(seen["before_apply"], (False, False))
        self.assertTrue({str(self.still), str(self.movie), *map(str, self.targets)}
                        .issubset(seen["review"]))
        self.assertEqual(list(self.output.iterdir()), [])

    def test_approved_review_publishes_the_exact_two_displayed_paths(self):
        from test_live_photo_plan import observed

        before = tuple(map(observed, (self.still, self.movie)))
        code, seen = self.run_from_selection()
        self.assertEqual(code, 0)
        self.assertEqual(seen["before_apply"], (False, False))
        self.assertIn("Both Live Photo files were published.", seen["message"])
        self.assertEqual(tuple(map(observed, (self.still, self.movie))), before)
        self.assertEqual(tuple(path.read_bytes() for path in self.targets),
                         (b"JPEG:synthetic-pair", b"MOV:synthetic-pair"))

    def test_changed_resource_after_review_fails_without_replanning(self):
        def replace_movie():
            replacement = self.movie.with_suffix(".tmp")
            replacement.write_bytes(self.movie.read_bytes())
            replacement.replace(self.movie)

        code, seen = self.run_from_selection(before_apply=replace_movie)
        self.assertEqual(code, 1)
        self.assertIn("Source changed after preview", seen["message"])
        self.assertEqual(list(self.output.iterdir()), [])

    def test_second_collision_is_reported_as_partial_with_the_first_path(self):
        from unittest.mock import patch

        link = os.link

        def add_collision(source, name, **kwargs):
            if name == self.targets[1].name:
                self.targets[1].write_bytes(b"external file")
            return link(source, name, **kwargs)

        with patch.object(os, "link", side_effect=add_collision):
            code, seen = self.run_from_selection()
        self.assertEqual(code, 1)
        self.assertIn("publication was incomplete", seen["message"])
        self.assertIn(f"Published — {self.targets[0]}", seen["message"])
        self.assertIn(f"No publication recorded — {self.targets[1]}", seen["message"])
        self.assertEqual(self.targets[1].read_bytes(), b"external file")

    def test_incomplete_or_ambiguous_selection_does_not_open_review(self):
        for selection in ((self.still,), (self.still, self.movie, self.movie.with_name("extra.MOV"))):
            with self.subTest(selection=selection):
                code, seen = self.run_from_selection(selection=selection)
                self.assertEqual(code, 1)
                self.assertIn("Select exactly one JPEG or HEIC still and its MOV companion", seen["message"])
                self.assertNotIn("review", seen)
                self.assertFalse(self.calls)

    def test_durability_warning_keeps_both_paths_visible_in_the_result(self):
        from unittest.mock import patch

        fsync = os.fsync
        destination = self.output.stat()

        def fail_after_second_link(fd):
            info = os.fstat(fd)
            if self.targets[1].exists() and (info.st_dev, info.st_ino) == (
                destination.st_dev, destination.st_ino,
            ):
                raise OSError("injected post-link durability failure")
            return fsync(fd)

        with patch.object(os, "fsync", side_effect=fail_after_second_link):
            code, seen = self.run_from_selection()
        self.assertEqual(code, 0)
        self.assertIn("published with a warning", seen["message"])
        self.assertIn("injected post-link durability failure", seen["message"])
        for target in self.targets:
            self.assertIn(f"Published — {target}", seen["message"])
            self.assertTrue(target.is_file())

    def test_cancel_between_publications_reports_the_retained_still(self):
        from threading import Event
        from unittest.mock import patch
        pending_cancel = Event()
        cancel_noticed = Event()
        link = os.link

        def wait_for_cancel(source, name, **kwargs):
            link(source, name, **kwargs)
            if name == self.targets[0].name:
                pending_cancel.set()
                cancel_noticed.wait(2)

        with patch.object(os, "link", side_effect=wait_for_cancel):
            code, seen = self.run_from_selection(publication_cancel=(pending_cancel, cancel_noticed))
        self.assertEqual(code, 1)
        self.assertIn("stopped after cancellation", seen["message"])
        self.assertIn(f"Published — {self.targets[0]}", seen["message"])
        self.assertTrue(self.targets[0].is_file())
        self.assertFalse(self.targets[1].exists())
