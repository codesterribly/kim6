"""Native GIF-to-APNG reviewed publication and playback regression."""
import copy
from pathlib import Path
import shutil
import tempfile
import unittest

import kim_convert
import kim_image_encoding as encoding
import kim_preview as preview

from kim_destination import logical_absolute
from test_tiff_encoder_controls import snapshot

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


@unittest.skipUnless(
    Image is not None and all(
        shutil.which(tool)
        for tool in ("magick", "exiftool", "ffmpeg", "ffprobe")
    ),
    "Native animation dependencies required",
)
class ApngPlaybackNativeTests(unittest.TestCase):
    @staticmethod
    def observe(path):
        frames = []
        with Image.open(path) as image:
            loop = image.info.get("loop")
            for index in range(image.n_frames):
                image.seek(index)
                rgba = image.convert("RGBA")
                data = bytearray(rgba.tobytes())
                for offset in range(0, len(data), 4):
                    if data[offset + 3] == 0:
                        data[offset:offset + 3] = bytes(3)
                frames.append((
                    rgba.size,
                    image.info.get("duration"),
                    bytes(data),
                ))
        return loop, frames

    def test_reviewed_gif_to_apng_playback(self):
        with tempfile.TemporaryDirectory(
            prefix="kimng-apng-playback-"
        ) as folder:
            root = Path(folder)
            frames = []

            for x, color in (
                (2, (255, 0, 0, 255)),
                (12, (0, 255, 0, 255)),
                (22, (0, 0, 255, 255)),
            ):
                frame = Image.new("RGBA", (40, 30))
                ImageDraw.Draw(frame).rectangle(
                    (x, 5, x + 9, 17), fill=color
                )
                frames.append(frame)

            for loop, plays in (
                (None, 1), (0, 0), (1, 2),
                (2, 3), (65534, 65535), (65535, 65536),
            ):
                with self.subTest(loop=loop):
                    directory = root / str(loop)
                    directory.mkdir()
                    source = directory / "input.gif"
                    target = directory / "input.apng"

                    options = dict(
                        save_all=True,
                        append_images=frames[1:],
                        duration=[100, 200, 300],
                        disposal=2,
                        optimize=False,
                    )

                    if loop is not None:
                        options["loop"] = loop

                    frames[0].save(source, **options)
                    _, expected = self.observe(source)
                    before = snapshot(source)

                    req = kim_convert.parse_convert_args([
                        "--format", "apng",
                        "--output-dir", str(directory),
                        "--", str(source),
                    ])

                    config = kim_convert._build_convert_config(
                        "apng", req
                    )

                    plan = preview.build_plan(
                        "convert", "create", [str(source)],
                        config, [str(target)],
                    )

                    self.assertEqual(
                        plan["entries"][0]["status"], "change", plan
                    )

                    approved = preview.convert_approval_plan(plan)

                    request = dict(
                        operation="convert",
                        policy="create",
                        sources=[str(source)],
                        config=copy.deepcopy(config),
                        destination=str(directory),
                        reviewed_targets={
                            logical_absolute(str(source)): str(target),
                        },
                    )

                    result = encoding.execute_reviewed_image_batch(
                        approved, expected_request=request,
                    )

                    if plays == 65536:
                        self.assertFalse(result[0]["ok"], result)
                        self.assertIn(
                            "muxer limit of 65535",
                            result[0]["error"],
                        )
                        self.assertFalse(target.exists())
                        self.assertEqual(snapshot(source), before)
                        continue

                    self.assertTrue(result[0]["ok"], result)
                    actual_plays, actual = self.observe(target)
                    self.assertEqual(actual_plays, plays)
                    self.assertEqual(actual, expected)
                    self.assertEqual(snapshot(source), before)
