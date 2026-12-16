"""Qualification of resource-admitted independent Recipe execution."""

import copy
import hashlib
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import kim_recipe_core as core
import kim_image_encoding as encoding

from kim_process import (
    inspection_context,
    open_inspection_fd,
    run_process,
    source_token,
)
from kim_recipe_params import resolve_recipe


class ConcurrentRecipeTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="kimng-concurrent-recipe-"
        )
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.sources = []

        profile = encoding.find_srgb_profile()
        self.assertTrue(profile)

        for index in range(4):
            source = self.root / f"source-{index}.jpg"

            self.command(
                "magick",
                "-size", "127x83",
                "gradient:red-blue",
                "-fill", "yellow",
                "-draw", "rectangle 3,5 21,37",
                "-depth", "8",
                "-profile", str(profile),
                str(source),
            )

            self.command(
                "exiftool",
                "-overwrite_original",
                "-Orientation#=1",
                "-GPSLatitude=42",
                "-GPSLatitudeRef=N",
                "-GPSLongitude=71",
                "-GPSLongitudeRef=W",
                "-Artist=Previous creator",
                str(source),
            )

            os.utime(
                source,
                ns=(10**18, 15 * 10**17),
            )

            self.sources.append(source)

        self.before = {
            source: self.signature(source)
            for source in self.sources
        }

        self.recipe = resolve_recipe(
            next(
                recipe for recipe in core.builtins()
                if recipe["id"] == "web-export"
            )
        )

        self.recipe["steps"] = [
            {"op": "image.auto_orient"},
            {
                "op": "image.convert",
                "format": "webp",
                "quality": 95,
            },
            {
                "op": "metadata.strip_all",
                "retain_icc": True,
            },
            {
                "op": "metadata.creator",
                "value": "Qualified Recipe Creator",
            },
        ]

    def command(self, *args):
        result = run_process(
            list(args), timeout=60
        )

        self.assertEqual(
            result.returncode, 0, result.stderr
        )

        return result.stdout

    def digest(self, path):
        with os.fdopen(
            open_inspection_fd(path), "rb"
        ) as stream:
            return hashlib.file_digest(
                stream, "sha256"
            ).hexdigest()

    def signature(self, path):
        info = path.stat()

        return (
            self.digest(path),
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_atime_ns,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    def approved(self, name):
        destination = self.root / name
        destination.mkdir()

        recipe = copy.deepcopy(self.recipe)
        recipe["destination"] = {
            "mode": "directory",
            "ask": False,
            "path": str(destination),
        }

        rows = core.preview(recipe, self.sources)

        self.assertEqual(
            [row.problems for row in rows],
            [[] for _ in self.sources],
        )

        approved = core.approve_rows(
            recipe, self.sources, rows
        )

        return recipe, approved

    def execute(self, recipe, approved, workers, **kwargs):
        with patch.dict(
            os.environ,
            {"KIMNG_BATCH_WORKERS": str(workers)},
        ):
            # The resource allocator itself is already
            # independently qualified. Force an admitted
            # worker count here to exercise the scheduler
            # even on a small CI machine.
            with patch(
                "kim_process.derivative_worker_budget",
                side_effect=lambda entries, requested: {
                    "workers": min(workers, requested),
                },
            ):
                if workers > 1:
                    self.assertEqual(
                        core._recipe_execution_budget(
                            recipe, approved, False
                        )["workers"],
                        workers,
                    )

                return core.execute(
                    recipe,
                    self.sources,
                    approved_plan=approved,
                    **kwargs,
                )

    def assert_originals(self):
        self.assertEqual(
            {
                path: self.signature(path)
                for path in self.sources
            },
            self.before,
        )

        self.assertFalse(
            list(self.root.rglob(".kimng-stage.*"))
        )

    def test_complete_recipe_equivalence(self):
        reference = None

        for workers in (1, 2, 4):
            recipe, approved = self.approved(
                f"workers-{workers}"
            )

            results = self.execute(
                recipe, approved, workers
            )

            self.assertEqual(len(results), 4)

            self.assertTrue(
                all(item["ok"] for item in results),
                results,
            )

            self.assertEqual(
                [item["output"] for item in results],
                [item.output for item in approved],
            )

            actual = []

            for source, result in zip(
                self.sources, results
            ):
                output = Path(result["output"])

                self.assertEqual(
                    encoding.inspect_protected_icc(
                        output,
                        source_token(output.lstat()),
                    ),
                    encoding.inspect_protected_icc(
                        source,
                        source_token(source.lstat()),
                    ),
                )

                creator = self.command(
                    "exiftool",
                    "-s3", "-EXIF:Artist",
                    str(output),
                ).decode().strip()

                self.assertEqual(
                    creator, "Qualified Recipe Creator"
                )

                gps = self.command(
                    "exiftool",
                    "-s3", "-GPS:all",
                    str(output),
                )

                self.assertEqual(gps.strip(), b"")

                actual.append(self.digest(output))

            if reference is None:
                reference = actual
            else:
                self.assertEqual(actual, reference)

            self.assert_originals()

    def test_concurrent_late_collision(self):
        recipe, approved = self.approved("collision")

        target = Path(approved[1].output)
        target.write_bytes(b"occupied")

        results = self.execute(
            recipe, approved, 4
        )

        self.assertEqual(len(results), 4)
        self.assertFalse(results[1]["ok"])
        self.assertEqual(
            target.read_bytes(), b"occupied"
        )

        self.assertTrue(
            all(
                result["ok"]
                for index, result in enumerate(results)
                if index != 1
            ),
            results,
        )

        self.assert_originals()

    def test_concurrent_cancellation_settles_publication(self):
        recipe, approved = self.approved("cancelled")
        stop = threading.Event()
        reported = []

        def completed(result, index, total):
            reported.append(result)

            if result["ok"]:
                stop.set()

        with inspection_context(cancelled=stop.is_set):
            results = self.execute(
                recipe,
                approved,
                2,
                progress=completed,
            )

        self.assertTrue(stop.is_set())
        self.assertEqual(len(results), len(reported))

        published = {
            item["output"]
            for item in results
            if item["ok"]
        }

        actual = {
            item.output
            for item in approved
            if Path(item.output).is_file()
        }

        self.assertTrue(published)
        self.assertEqual(published, actual)
        self.assert_originals()


if __name__ == "__main__":
    unittest.main()
