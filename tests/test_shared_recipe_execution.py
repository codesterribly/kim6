"""Shared approved Recipe worker policy and lifecycle tests."""

import copy
from contextlib import contextmanager, ExitStack
from threading import Event
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

import kim_recipe_execution as execution


class SharedRecipeExecutionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = (
            QCoreApplication.instance()
            or QCoreApplication([])
        )

    def setUp(self):
        self.recipe = {"steps": [{"op": "test.operation"}]}
        self.files = ["/tmp/fixture-a.jpg", "/tmp/fixture-b.jpg"]
        self.approved = object()
        self.events = []

    @contextmanager
    def policy(self, name, *values):
        self.events.append(("enter", name, values))
        try:
            yield
        finally:
            self.events.append(("leave", name, values))

    @contextmanager
    def policies(self):
        with ExitStack() as stack:
            for module, name, policy in (
                (
                    "kim_recipe_image",
                    "standalone_crop_metadata_fallback",
                    "crop",
                ),
                (
                    "kim_recipe_image",
                    "standalone_overlay_metadata_policy",
                    "overlay",
                ),
                (
                    "kim_recipe_image",
                    "automatic_watermark_metadata_fallback",
                    "watermark",
                ),
                (
                    "kim_image_ops",
                    "logo_inspections",
                    "logo",
                ),
            ):
                stack.enter_context(
                    patch(
                        module + "." + name,
                        side_effect=lambda *values, p=policy:
                            self.policy(p, *values),
                    )
                )
            yield

    def worker(self, **kwargs):
        return execution.RecipeWorker(
            self.recipe,
            self.files,
            approved_plan=self.approved,
            **kwargs,
        )

    def test_operation_policies_and_approval(self):
        for crop in (False, True):
            with self.subTest(crop=crop):
                self.events.clear()

                chosen = {"example": 3}

                worker = self.worker(
                    standalone_crop=crop,
                    chosen=None if crop else chosen,
                    omit_overlay_metadata=True,
                    auto_metadata_fallback=True,
                )

                stages = []
                started = []
                finished = []

                worker.stage_changed.connect(stages.append)

                worker.item_started.connect(
                    lambda path, index: started.append(
                        (path, index)
                    )
                )

                worker.item_finished.connect(
                    lambda result, index: finished.append(
                        (result, index)
                    )
                )

                def run(recipe, sources, selected, **kwargs):
                    from kim_process import stage, cancelled

                    self.assertEqual(recipe, self.recipe)
                    self.assertEqual(sources, self.files)

                    self.assertIs(
                        selected, None if crop else chosen
                    )

                    self.assertIs(
                        kwargs["approved_plan"], self.approved
                    )

                    self.assertEqual(
                        kwargs["stop_on_error"], crop
                    )

                    self.assertFalse(cancelled())

                    stage("Inspecting image")

                    for index, path in enumerate(sources, 1):
                        kwargs["started"](path, index)
                        kwargs["progress"](
                            {"ok": True, "source": path},
                            index,
                            len(sources),
                        )

                with self.policies(), patch.object(
                    execution, "execute", side_effect=run
                ) as engine:
                    worker.run()

                engine.assert_called_once()

                self.assertFalse(worker.error)
                self.assertFalse(worker.cancelled)
                self.assertEqual(len(worker.results), 2)
                self.assertEqual(stages, ["Inspecting image"])

                self.assertEqual(
                    started, list(zip(self.files, (1, 2)))
                )

                self.assertEqual(
                    [index for _, index in finished],
                    [1, 2],
                )

                if crop:
                    expected = [
                        ("enter", "crop", ()),
                        ("leave", "crop", ()),
                    ]
                else:
                    expected = [
                        ("enter", "overlay", (True,)),
                        ("enter", "watermark", (True,)),
                        ("enter", "logo", ()),
                        ("leave", "logo", ()),
                        ("leave", "watermark", (True,)),
                        ("leave", "overlay", (True,)),
                    ]

                self.assertEqual(self.events, expected)

    def test_recipe_and_selection_snapshot(self):
        expected = copy.deepcopy(self.recipe)
        worker = self.worker()

        self.recipe["steps"][0]["op"] = "changed"
        self.files.append("/tmp/fixture-c.jpg")

        with self.policies(), patch.object(
            execution, "execute"
        ) as engine:
            worker.run()

        args, kwargs = engine.call_args

        self.assertEqual(args[0], expected)
        self.assertEqual(len(args[1]), 2)
        self.assertIs(kwargs["approved_plan"], self.approved)

    def test_missing_approval_blocks_both_policies(self):
        for crop in (False, True):
            with self.subTest(crop=crop):
                worker = execution.RecipeWorker(
                    self.recipe,
                    self.files,
                    standalone_crop=crop,
                )

                with patch.object(execution, "execute") as engine:
                    worker.run()

                engine.assert_not_called()

                self.assertIn(
                    "Missing approved publication plan",
                    worker.error,
                )

                self.assertFalse(worker.cancelled)

    def test_partial_results_and_exception(self):
        for crop in (False, True):
            with self.subTest(crop=crop):
                worker = self.worker(standalone_crop=crop)

                result = {
                    "ok": False,
                    "source": self.files[0],
                    "error": "Publication blocked",
                }

                def fail(*args, **kwargs):
                    kwargs["progress"](result, 1, 2)
                    raise RuntimeError("Execution failed")

                with self.policies(), patch.object(
                    execution, "execute", side_effect=fail
                ):
                    worker.run()

                self.assertEqual(worker.results, [result])
                self.assertEqual(worker.error, "Execution failed")
                self.assertFalse(worker.cancelled)

    def test_context_initialization_failure_is_reported(self):
        worker = self.worker()

        with patch(
            "kim_image_ops.logo_inspections",
            side_effect=RuntimeError("Context unavailable"),
        ), patch.object(execution, "execute") as engine:
            worker.run()

        engine.assert_not_called()
        self.assertEqual(worker.error, "Context unavailable")

    def test_cancelled_result_is_preserved(self):
        worker = self.worker(standalone_crop=True)

        def run(*args, **kwargs):
            kwargs["progress"](
                {
                    "ok": False,
                    "cancelled": True,
                    "source": self.files[0],
                },
                1,
                2,
            )

        with self.policies(), patch.object(
            execution, "execute", side_effect=run
        ):
            worker.run()

        self.assertTrue(worker.cancelled)
        self.assertFalse(worker.error)
        self.assertEqual(len(worker.results), 1)

    def test_real_thread_interruption_and_context_cleanup(self):
        for crop in (False, True):
            with self.subTest(crop=crop):
                self.events.clear()

                worker = self.worker(standalone_crop=crop)
                entered = Event()
                exited = Event()

                def run(*args, **kwargs):
                    from kim_process import checkpoint

                    entered.set()

                    try:
                        deadline = time.monotonic() + 5

                        while time.monotonic() < deadline:
                            checkpoint()
                            time.sleep(.005)

                        raise AssertionError(
                            "Cancellation did not reach worker"
                        )
                    finally:
                        exited.set()

                with self.policies(), patch.object(
                    execution, "execute", side_effect=run
                ):
                    worker.start()

                    try:
                        self.assertTrue(entered.wait(3))
                        worker.requestInterruption()
                        self.assertTrue(worker.wait(7000))
                    finally:
                        worker.requestInterruption()
                        if worker.isRunning():
                            worker.wait()

                self.assertTrue(exited.is_set())
                self.assertFalse(worker.isRunning())
                self.assertTrue(worker.cancelled)
                self.assertFalse(worker.error)

                entered_policies = [
                    name for action, name, _ in self.events
                    if action == "enter"
                ]

                left_policies = [
                    name for action, name, _ in self.events
                    if action == "leave"
                ]

                self.assertEqual(
                    left_policies,
                    list(reversed(entered_policies)),
                )


    def test_out_of_order_completion_retains_review_order(self):
        worker = self.worker()
        first = {
            "source": self.files[0],
            "ok": False,
            "cancelled": True,
        }
        second = {
            "source": self.files[1],
            "ok": True,
            "output": "/tmp/fixture-b.webp",
        }

        def run(*args, **kwargs):
            progress = kwargs["progress"]
            progress(second, 2, 2)
            progress(first, 1, 2)
            return [first, second]

        with self.policies(), patch.object(
            execution, "execute", side_effect=run
        ):
            worker.run()

        self.assertEqual(
            worker.results, [first, second]
        )
        self.assertTrue(worker.cancelled)
        self.assertFalse(worker.error)


if __name__ == "__main__":
    unittest.main()
