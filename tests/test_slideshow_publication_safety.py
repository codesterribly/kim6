"""Publication-safety regressions for derived MP4 slideshows."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from support import Workspace
from test_slideshow import protected_signature

import kim_composition as composition
import kim_process


class SlideshowPublicationSafetyTests(unittest.TestCase):
    def setUp(self):
        required = (
            "ffmpeg", "ffprobe", "magick",
            "identify", "exiftool",
        )

        if not all(shutil.which(tool) for tool in required):
            self.skipTest("Slideshow dependencies unavailable")

        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.w.approve_overwrite()

        for name in required:
            link = self.w.bin / name
            link.unlink()
            link.symlink_to(shutil.which(name))

        self.source = self.w.png("input/photo.png")

        subprocess.run(
            [
                shutil.which("magick"),
                "-size", "8x8",
                "xc:red",
                str(self.source),
            ],
            check=True,
            capture_output=True,
            timeout=10,
        )

        self.before = protected_signature(self.source)

    def run_slideshow(self, *options):
        return self.w.dispatch(
            "slideshow",
            "--seconds-per-photo", "1",
            "--size", "160x120",
            "--fps", "1",
            *options,
            "--",
            self.source,
        )

    def assert_no_stages(self):
        self.assertFalse(
            list(self.w.root.rglob(".kimng-stage.*"))
        )

        self.assertFalse(
            list(self.w.root.rglob("ffmpeg-progress.txt"))
        )

        self.assertEqual(
            protected_signature(self.source),
            self.before,
        )

    def make_plan(self, destination):
        plan = composition.freeze_composition(
            [str(self.source)],
            str(destination),
        )

        plan["settings"] = {
            "seconds": 1,
            "size": "160x120",
            "fps": 1,
            "background": "black",
        }

        return plan

    def execute(self, plan):
        return composition.execute_composition(
            plan,
            lambda inputs, output:
                composition.render_slideshow(
                    inputs, output, plan
                ),
        )

    def test_explicit_destination_created_at_publish_is_preserved(self):
        destination = self.w.path("input/late-race.mp4")
        contender = b"created by another writer during encoding"

        plan = self.make_plan(destination)

        real_publish = kim_process.publish_completed_file
        calls = []

        def competing_writer(
            stage, directory_fd, name, **kwargs
        ):
            self.assertEqual(name, destination.name)
            self.assertTrue(Path(stage).is_file())
            self.assertGreater(Path(stage).stat().st_size, 0)

            # Introduce the collision after the publisher has
            # completed its preceding authorization checks.
            fd = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
                dir_fd=directory_fd,
            )

            with os.fdopen(fd, "wb") as stream:
                stream.write(contender)

            calls.append(name)

            # Exercise the actual atomic no-replace operation.
            return real_publish(
                stage, directory_fd, name, **kwargs
            )

        with patch.object(
            kim_process,
            "publish_completed_file",
            side_effect=competing_writer,
        ) as publisher:
            with self.assertRaises(
                (OSError, ValueError, kim_process.ProcessError)
            ):
                self.execute(plan)

            self.assertEqual(publisher.call_count, 1)

        self.assertEqual(calls, [destination.name])
        self.assertEqual(destination.read_bytes(), contender)
        self.assertFalse(
            list(destination.parent.glob("late-race_*.mp4"))
        )
        self.assert_no_stages()

    def test_implicit_destination_numbering_and_late_collision(self):
        occupied = self.w.path("input/photo_slideshow.mp4")
        numbered = self.w.path("input/photo_slideshow_1.mp4")
        later = self.w.path("input/photo_slideshow_2.mp4")

        contender = b"other writer's existing output"

        # Initial numbering is allowed before the plan is frozen.
        occupied.write_bytes(contender)

        result = self.run_slideshow()

        self.assertEqual(
            result.returncode, 0, result.stderr
        )
        self.assertEqual(occupied.read_bytes(), contender)
        self.assertTrue(numbered.is_file())
        self.assertFalse(later.exists())

        self.assert_no_stages()

        numbered_before = protected_signature(numbered)

        # A subsequently occupied frozen destination must not
        # authorize another numbered publication.
        plan = self.make_plan(later)

        race = b"late competing output"

        def render_then_collide(inputs, output):
            composition.render_slideshow(
                inputs, output, plan
            )

            self.assertTrue(Path(output).is_file())

            later.write_bytes(race)

        with self.assertRaisesRegex(
            ValueError, "Destination changed"
        ):
            composition.execute_composition(
                plan,
                render_then_collide,
            )

        self.assertEqual(later.read_bytes(), race)
        self.assertEqual(occupied.read_bytes(), contender)

        self.assertEqual(
            protected_signature(numbered),
            numbered_before,
        )

        self.assertFalse(
            self.w.path("input/photo_slideshow_3.mp4").exists()
        )
        self.assert_no_stages()

    def test_wrong_reported_container_refuses_publication(self):
        destination = self.w.path("input/invalid.mp4")
        plan = self.make_plan(destination)

        real_tool = composition.checked_tool
        probes = []

        def wrong_container(arguments, **kwargs):
            result = real_tool(arguments, **kwargs)

            if (
                arguments[0] == "ffprobe"
                and any(
                    "format_name" in argument
                    for argument in arguments
                )
            ):
                probes.append(tuple(arguments))

                try:
                    payload = json.loads(result)
                except (ValueError, TypeError):
                    lines = result.decode().splitlines()

                    self.assertTrue(any(
                        line.startswith("format_name=")
                        for line in lines
                    ))

                    return (
                        "\n".join(
                            "format_name=mpegts"
                            if line.startswith("format_name=")
                            else line
                            for line in lines
                        ) + "\n"
                    ).encode()

                self.assertIn("format", payload)
                self.assertIn("format_name", payload["format"])

                payload["format"]["format_name"] = "mpegts"

                return json.dumps(payload).encode()

            return result

        with (
            patch.object(
                composition,
                "checked_tool",
                side_effect=wrong_container,
            ),
            patch.object(
                composition,
                "publish_reviewed_derivative",
                wraps=composition.publish_reviewed_derivative,
            ) as publisher,
        ):
            with self.assertRaises(ValueError):
                self.execute(plan)

            self.assertEqual(publisher.call_count, 0)

        self.assertTrue(probes)
        self.assertFalse(destination.exists())
        self.assert_no_stages()

    def test_preexisting_destination_symlink_is_refused(self):
        sentinel = self.w.path("input/sentinel.bin")
        sentinel.write_bytes(b"keep this content")

        destination = self.w.path("input/existing.mp4")
        destination.symlink_to(sentinel)

        before_link = self.w.observe(destination)
        before_sentinel = protected_signature(sentinel)

        result = self.run_slideshow(
            "--output", destination
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            self.w.observe(destination), before_link
        )
        self.assertEqual(
            protected_signature(sentinel), before_sentinel
        )
        self.assert_no_stages()


if __name__ == "__main__":
    unittest.main()
