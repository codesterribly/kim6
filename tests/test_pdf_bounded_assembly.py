import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

from kim_composition import (
    render_pdf_composition,
    verify_pdf_document,
)

@unittest.skipUnless(
    all(shutil.which(x) for x in ("magick", "pdfunite", "pdfseparate")),
    "PDF assembly tools unavailable",
)
class BoundedPDFTests(unittest.TestCase):
    def test_print_and_album_multiple_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            images = []

            for index in range(5):
                image = root / f"image-{index}.png"
                subprocess.run([
                    "magick", "-size", "120x80",
                    f"xc:#{index * 400000 + 100000:06x}",
                    str(image),
                ], check=True)
                images.append(str(image))

            cases = (
                ("print", {"layout": "1"}, 2, 842, 595),
                ("album", {
                    "layout": "4",
                    "caption_mode": "none",
                    "capture_date": False,
                    "camera_lens": False,
                    "captions": [""] * 5,
                }, 3, 595, 842),
            )

            for operation, settings, count, width, height in cases:
                with self.subTest(operation=operation):
                    output = root / f"{operation}.pdf"
                    plan = {
                        "sources": [{"source": p} for p in images],
                        "settings": settings,
                    }
                    render_pdf_composition(
                        images, output, plan, operation
                    )
                    verify_pdf_document(output, count, width, height)

if __name__ == "__main__":
    unittest.main()
