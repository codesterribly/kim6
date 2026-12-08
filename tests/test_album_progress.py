"""Shared composition execution, progress and publication safety."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/bin"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import kim_composition as composition
import kim_job as job
from kim_process import (
    ProcessCancelled,
    checkpoint,
    open_inspection_fd,
    run_process,
    stage,
)

NOTE = 'Originals are not being changed. KIMng saves only the exact reviewed filenames. A collision blocks publication and requires a new review. Finished results stay put if you cancel or something fails.'


def protected_signature(path):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").digest()

    info = Path(path).stat()

    return (
        info.st_dev, info.st_ino, info.st_size,
        info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns,
        info.st_mode, digest,
    )


class CompositionFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        required = ("magick", "identify", "exiftool", "pdfinfo")
        if not all(shutil.which(tool) for tool in required):
            self.skipTest("Image and PDF dependencies required")

        temp = tempfile.TemporaryDirectory(prefix="kimng-native-composition-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

        self.jpg = self.root / "photo 雪.jpg"
        self.psd = self.root / "layered.psd"

        self.command("magick", "-size", "32x24", "xc:red", self.jpg)

        self.command(
            "magick", "-size", "32x24", "xc:red",
            "-size", "32x24", "xc:blue", self.psd,
        )

        self.sources = [str(self.psd), str(self.jpg)]

        self.before = {
            source: protected_signature(source)
            for source in self.sources
        }

        self.messages = []
        self.output = self.root / "result.tiff"

    def command(self, *arguments):
        return subprocess.run(
            list(map(str, arguments)),
            check=True, capture_output=True, timeout=30,
        ).stdout

    def plan(self, target=None, sources=None):
        return composition.freeze_composition(
            self.sources if sources is None else sources,
            str(target or self.output),
        )

    def assert_clean(self):
        self.assertFalse(list(self.root.rglob(".kimng-stage.*")))

        for source, signature in self.before.items():
            self.assertEqual(protected_signature(source), signature)

    def execute(self, plan, renderer, cancelled=lambda: False):
        try:
            return composition.execute_composition(
                plan, renderer, cancelled=cancelled,
                progress=lambda *args: self.messages.append(args),
            )
        finally:
            self.assert_clean()

    def assert_ordered_tiff(self, output=None, count=2):
        output = output or self.output

        result = self.command(
            "magick", "identify", "-format", "%n\n", output
        )

        self.assertEqual(
            result.splitlines(),
            [str(count).encode()] * count,
        )

    def cancel_owned_renderer(self, renderer, target=None):
        plan = self.plan(target)
        entered = threading.Event()
        cancelled = threading.Event()
        pidfile = self.root / "owned-child"

        unrelated = subprocess.Popen(["/bin/sleep", "30"])

        def stop_unrelated():
            if unrelated.poll() is None:
                unrelated.terminate()
            unrelated.wait(timeout=5)

        self.addCleanup(stop_unrelated)

        def held(inputs, output):
            entered.set()
            script = (
                "import os,subprocess,sys,time\n"
                "from pathlib import Path\n"
                "child=subprocess.Popen(['/bin/sleep','30'])\n"
                "Path(sys.argv[1]).write_text(str(child.pid))\n"
                "time.sleep(30)\n"
            )
            run_process(
                [sys.executable, "-c", script, str(pidfile)],
                timeout=10,
            )
            renderer(inputs, output)

        def request_cancel():
            deadline = time.monotonic() + 5
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            cancelled.set()

        waiter = threading.Thread(target=request_cancel)
        waiter.start()

        try:
            with self.assertRaises(ProcessCancelled):
                self.execute(plan, held, cancelled.is_set)
        finally:
            cancelled.set()
            waiter.join(timeout=6)

        self.assertFalse(waiter.is_alive())
        self.assertTrue(entered.is_set())
        self.assertTrue(pidfile.exists())
        self.assertIsNone(unrelated.poll())
        self.assertFalse(Path(plan["target"]).exists())

        child = Path("/proc") / pidfile.read_text() / "stat"

        if child.exists():
            self.assertEqual(child.read_text().split()[2], "Z")


class AlbumProgressTests(CompositionFixture):
    def test_real_mixed_psd_jpeg_composition_and_stage_order(self):
        self.execute(self.plan(), composition.render_tiff)
        self.assert_ordered_tiff()

        labels = [message[0] for message in self.messages]

        for name in ("layered.psd", "photo 雪.jpg"):
            self.assertTrue(any(name in label for label in labels), labels)

        positions = [
            next(i for i, label in enumerate(labels) if text in label)
            for text in (
                "Preparing image",
                "Rendering multi-page TIFF",
                "Verifying multi-page TIFF",
                "Publishing approved output",
            )
        ]
        self.assertEqual(positions, sorted(positions))

    def test_single_jpeg_and_psd_each_publish_valid_tiff(self):
        for source in self.sources:
            with self.subTest(source=source):
                target = self.root / (Path(source).stem + ".tiff")
                self.execute(
                    self.plan(target, [source]),
                    composition.render_tiff,
                )
                self.assert_ordered_tiff(target, 1)

    def test_cancel_before_source_work(self):
        with patch.object(
            composition, "prepare_composition_inputs"
        ) as prepare:
            with self.assertRaises(ProcessCancelled):
                self.execute(
                    self.plan(), composition.render_tiff,
                    cancelled=lambda: True,
                )

            prepare.assert_not_called()

        self.assertFalse(self.output.exists())

    def test_cancel_during_source_preparation(self):
        cancelled = threading.Event()
        actual = composition.prepare_composition_inputs

        def stop(plan, workspace):
            cancelled.set()
            return actual(plan, workspace)

        with patch.object(
            composition, "prepare_composition_inputs",
            side_effect=stop,
        ):
            with self.assertRaises(ProcessCancelled):
                self.execute(
                    self.plan(), composition.render_tiff,
                    cancelled.is_set,
                )

        self.assertFalse(self.output.exists())

    def test_cancel_during_rendering_stops_owned_process_group(self):
        self.cancel_owned_renderer(composition.render_tiff)

    def test_cancel_after_valid_render_never_publishes(self):
        cancelled = threading.Event()

        def render(inputs, output):
            composition.render_tiff(inputs, output)
            cancelled.set()

        with self.assertRaises(ProcessCancelled):
            self.execute(self.plan(), render, cancelled.is_set)

        self.assertFalse(self.output.exists())

    def test_render_failure_never_publishes(self):
        def render(inputs, output):
            output.write_bytes(b"incomplete output")
            raise RuntimeError("Synthetic renderer failure")

        with self.assertRaisesRegex(RuntimeError, "renderer failure"):
            self.execute(self.plan(), render)

        self.assertFalse(self.output.exists())

    def test_verification_failure_never_publishes(self):
        actual = composition.frame_geometry

        def verify(path, **kwargs):
            if kwargs.get("verify_output"):
                raise ValueError("Synthetic verification failure")
            return actual(path, **kwargs)

        with patch.object(
            composition, "frame_geometry", side_effect=verify
        ):
            with self.assertRaisesRegex(ValueError, "verification failure"):
                self.execute(self.plan(), composition.render_tiff)

        self.assertFalse(self.output.exists())

    def test_collision_before_review_can_allocate_new_name(self):
        self.output.write_bytes(b"existing destination")

        selected = composition.choose_cli_target(
            str(self.output), self.sources
        )

        self.assertNotEqual(selected, str(self.output))

        self.execute(
            self.plan(selected), composition.render_tiff
        )

        self.assertEqual(self.output.read_bytes(), b"existing destination")
        self.assert_ordered_tiff(Path(selected))

    def test_late_collision_is_preserved_without_renumbering(self):
        plan = self.plan()

        def render(inputs, output):
            composition.render_tiff(inputs, output)
            self.output.write_bytes(b"late contender")

        with self.assertRaises((ValueError, OSError)):
            self.execute(plan, render)

        self.assertEqual(self.output.read_bytes(), b"late contender")
        self.assertFalse((self.root / "result_1.tiff").exists())

    def test_graphical_progress_exists_before_execution(self):
        actual = composition.execute_composition
        observed = []

        def inspect(*args, **kwargs):
            observed.append(True)
            return actual(*args, **kwargs)

        with patch.object(
            composition, "execute_composition", side_effect=inspect
        ), patch.object(
            job, "present_batch_completion"
        ) as report:
            result = composition.run_composition_job(
                self.plan(), composition.render_tiff,
                "TIFF document", graphical=True,
            )

        self.assertEqual(result, 0)
        self.assertEqual(observed, [True])
        self.assert_ordered_tiff()
        self.assert_clean()

        report.assert_called_once()
        self.assertEqual(
            report.call_args.kwargs["outputs"], (str(self.output),)
        )


class RunNoteTests(unittest.TestCase):
    def test_exact_copy_and_native_qt_wrapping(self):
        import test_recipes
        test_recipes.RecipeGuiTests.run_gui(self,'''
from PySide6.QtWidgets import QApplication,QLabel
from PySide6.QtGui import QFontMetrics
from kim_recipe_run import RunRecipeDialog
from kim_recipe_core import builtins
app=QApplication([])
w=RunRecipeDialog(builtins()[0],[])
note=next(label for label in w.findChildren(QLabel) if label.text()==''' + repr(NOTE) + ''')
assert note.wordWrap() and note.font()==app.font()
w.show(); app.processEvents()
heights=[]
for width in (1120,800):
    w.resize(width,720); app.processEvents()
    required=note.heightForWidth(note.width())
    assert note.height()>=required,(note.height(),required)
    assert note.height()<=4*QFontMetrics(note.font()).lineSpacing()
    assert note.geometry().bottom()<w.height()
    heights.append(required)
assert heights[1]>heights[0],heights
w.grab().save('/tmp/kimng-run-note-verified.png')
w.reject()
''')
