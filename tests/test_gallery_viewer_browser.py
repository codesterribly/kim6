"""Real Chrome checks for the local gallery viewer.

Dependency absence is a visible unittest skip. Browser startup and DevTools
problems are errors with environment/automation markers, never passing skips.
"""

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/bin"))

try:
    from websockets.sync.client import connect as websocket_connect
except ImportError:  # pragma: no cover - environment-specific browser support
    websocket_connect = None

from kim_story_publication import StoryDocument, StoryElement, render_website  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402


class GalleryViewerBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chrome = shutil.which("google-chrome")
        if not cls.chrome:
            raise unittest.SkipTest("DEPENDENCY_MISSING: google-chrome executable")
        if websocket_connect is None:
            raise unittest.SkipTest("DEPENDENCY_MISSING: Python websockets package")

    def test_viewer_navigation_zoom_escape_focus_and_mobile_overflow(self):
        artifact_value = os.environ.get("KIM_GALLERY_BROWSER_ARTIFACT_DIR")
        artifact_dir = (Path(artifact_value) if artifact_value else
                        Path(tempfile.mkdtemp(prefix="kim-gallery-browser-artifacts-")))
        artifact_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="kim-gallery-viewer-browser-") as temp:
            root = Path(temp)
            (root / "images").mkdir()
            elements = []
            for index, color in enumerate((0xff337799, 0xffb76c42), 1):
                image = QImage(720, 480, QImage.Format_RGB32)
                image.fill(color)
                self.assertTrue(image.save(str(root / f"images/{index:04d}.jpg"), "JPEG"))
                elements.append(StoryElement(
                    "image", f"frame-{index}", f"Frame {index}", "", "",
                    f"images/{index:04d}.jpg", f"/private/source-{index}.jpg",
                    image_width=720, image_height=480,
                    description=f"Description for frame {index}.\n\nSecond paragraph for frame {index}.",
                ))
            rendered = render_website(StoryDocument(
                "Viewer test", "A local browser test.", "photo-essay", "modern",
                True, tuple(elements), layout="one-per-section",
            ))
            (root / "index.html").write_text(rendered.html, encoding="utf-8")
            (root / "style.css").write_text(rendered.css, encoding="utf-8")
            (root / "gallery-viewer.css").write_text(rendered.viewer_css, encoding="utf-8")
            (root / "gallery-viewer.js").write_text(rendered.viewer_js, encoding="utf-8")

            profile = root / "chrome-profile"
            process = subprocess.Popen(
                [self.chrome, "--headless=new", "--disable-gpu", "--no-first-run",
                 "--disable-background-networking", "--disable-sync",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                 "--remote-allow-origins=http://localhost",
                 f"--user-data-dir={profile}", "about:blank"],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            websocket = None
            try:
                endpoint_file = profile / "DevToolsActivePort"
                deadline = time.monotonic() + 12
                while not endpoint_file.exists() and time.monotonic() < deadline:
                    if process.poll() is not None:
                        stderr = process.stderr.read() if process.stderr else ""
                        self.fail(
                            "BROWSER_STARTUP_BLOCKED: Chrome exited before DevTools started "
                            f"(exit {process.returncode}): {stderr.strip()}"
                        )
                    time.sleep(.05)
                if not endpoint_file.exists():
                    self.fail(
                        "BROWSER_STARTUP_BLOCKED: Chrome did not create DevToolsActivePort "
                        "within 12 seconds"
                    )
                port = endpoint_file.read_text(encoding="utf-8").splitlines()[0]
                try:
                    tabs = json.loads(urlopen(
                        f"http://127.0.0.1:{port}/json/list", timeout=2).read())
                    target = next(tab for tab in tabs if tab.get("type") == "page")
                    websocket = websocket_connect(
                        target["webSocketDebuggerUrl"], origin="http://localhost",
                        open_timeout=5)
                except Exception as exc:
                    raise RuntimeError(
                        "BROWSER_AUTOMATION_FAILED: DevTools localhost/websocket connection failed: "
                        f"{exc}"
                    ) from exc

                next_id = 0
                browser_errors = []

                def command(method, params=None):
                    nonlocal next_id
                    next_id += 1
                    request_id = next_id
                    try:
                        websocket.send(json.dumps({
                            "id": request_id, "method": method, "params": params or {},
                        }))
                        while True:
                            response = json.loads(websocket.recv(timeout=10))
                            if response.get("id") == request_id:
                                if "error" in response:
                                    raise RuntimeError(response["error"])
                                return response.get("result", {})
                            if (response.get("method") == "Runtime.exceptionThrown"
                                    or response.get("method") == "Log.entryAdded"
                                    and response.get("params", {}).get("entry", {}).get("level") == "error"):
                                browser_errors.append(response)
                    except Exception as exc:
                        raise RuntimeError(
                            f"BROWSER_AUTOMATION_FAILED: DevTools {method}: {exc}"
                        ) from exc

                def evaluate(expression):
                    result = command("Runtime.evaluate", {
                        "expression": expression, "returnByValue": True,
                        "awaitPromise": True,
                    })
                    remote = result.get("result", {})
                    if remote.get("exceptionDetails"):
                        raise RuntimeError(
                            "BROWSER_AUTOMATION_FAILED: JavaScript evaluation: "
                            f"{remote['exceptionDetails']}"
                        )
                    return remote.get("value")

                def save_screenshot(name):
                    screenshot = command("Page.captureScreenshot", {
                        "format": "png", "fromSurface": True,
                        "captureBeyondViewport": False,
                    })
                    data = base64.b64decode(screenshot.get("data", ""))
                    self.assertGreater(len(data), 24, f"empty screenshot: {name}")
                    self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n",
                                     f"invalid PNG screenshot: {name}")
                    path = artifact_dir / name
                    path.write_bytes(data)
                    return path

                command("Runtime.enable")
                command("Log.enable")
                command("Page.enable")
                command("Page.navigate", {"url": (root / "index.html").as_uri()})
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if evaluate("document.readyState === 'complete' && !!document.getElementById('gallery-viewer')"):
                        break
                    time.sleep(.05)
                self.assertTrue(evaluate("document.readyState === 'complete'"))
                self.assertEqual(evaluate("location.protocol"), "file:")
                self.assertEqual(evaluate("document.querySelectorAll('.gallery-viewer-trigger').length"), 2)
                alignment = json.loads(evaluate(
                    "JSON.stringify(Array.from(document.querySelectorAll('.image-story-item'), "
                    "item => ({id: item.dataset.elementId, image: "
                    "item.querySelector('.photograph img').alt, description: "
                    "item.querySelector('.image-description').dataset.descriptionFor, "
                    "text: item.querySelector('.image-description').innerText})))"))
                self.assertEqual([item["id"] for item in alignment], ["frame-1", "frame-2"])
                for index, item in enumerate(alignment, 1):
                    self.assertEqual(item["description"], item["id"])
                    self.assertIn(f"Frame {index}", item["image"])
                    self.assertIn(f"Description for frame {index}", item["text"])
                    self.assertIn(f"Second paragraph for frame {index}", item["text"])
                self.assertTrue(evaluate("document.querySelector('.photograph img').naturalWidth === 720"))

                command("Emulation.setDeviceMetricsOverride", {
                    "width": 1440, "height": 900, "deviceScaleFactor": 1,
                    "mobile": False,
                })
                evaluate("window.scrollTo({left: 0, top: 0, behavior: 'instant'})")
                desktop_path = save_screenshot("gallery-desktop.png")

                evaluate("window.scrollTo({left: 0, top: 420, behavior: 'instant'})")
                start_scroll = evaluate("window.scrollY")
                self.assertGreater(start_scroll, 0, "Expected non-zero scroll position before opening viewer")
                evaluate("document.querySelectorAll('.gallery-viewer-trigger')[0].click()")
                self.assertTrue(evaluate("document.getElementById('gallery-viewer').open"))
                self.assertEqual(evaluate("location.hash"), "#image-0001")
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 1 of 2")
                self.assertTrue(evaluate("document.querySelector('[data-viewer-action=previous]').disabled"))
                self.assertTrue(evaluate("document.querySelector('[data-viewer-action=zoom-out]').disabled"))
                self.assertEqual(evaluate("document.querySelector('[data-viewer-action=fit]').getAttribute('aria-pressed')"), "true")
                desktop_viewer_path = save_screenshot("gallery-desktop-viewer.png")
                evaluate("document.querySelector('[data-viewer-action=zoom-in]').click()")
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__image').style.getPropertyValue('--gallery-viewer-zoom')"), "1.5")
                # Mouse-wheel zoom within stage and drag-to-pan when zoomed.
                evaluate(
                    "(()=>{const s=document.querySelector('.gallery-viewer__stage');"
                    "const r=s.getBoundingClientRect();"
                    "s.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,clientX:r.left+r.width*0.75,"
                    "clientY:r.top+r.height*0.75,bubbles:true,cancelable:true}));})()"
                )
                self.assertGreater(
                    float(evaluate("document.querySelector('.gallery-viewer__image').style.getPropertyValue('--gallery-viewer-zoom')")),
                    1.5,
                )
                evaluate(
                    "(()=>{const s=document.querySelector('.gallery-viewer__stage');"
                    "s.scrollLeft=80; s.scrollTop=60;"
                    "s.dispatchEvent(new PointerEvent('pointerdown',{pointerType:'mouse',button:0,pointerId:1,clientX:300,clientY:300,bubbles:true}));"
                    "s.dispatchEvent(new PointerEvent('pointermove',{pointerType:'mouse',button:0,pointerId:1,clientX:240,clientY:260,bubbles:true}));"
                    "s.dispatchEvent(new PointerEvent('pointerup',{pointerType:'mouse',button:0,pointerId:1,clientX:240,clientY:260,bubbles:true}));})()"
                )
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 1 of 2")
                # Fit reset returns to 1x.
                evaluate("document.querySelector('[data-viewer-action=fit]').click()")
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__image').style.getPropertyValue('--gallery-viewer-zoom')"), "1")
                evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowRight', bubbles:true}))")
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 2 of 2")
                self.assertEqual(evaluate("location.hash"), "#image-0002")
                # Browser Back and Forward between images.
                evaluate("new Promise(resolve=>{window.addEventListener('popstate',()=>resolve(true),{once:true});history.back();})")
                self.assertTrue(evaluate("document.getElementById('gallery-viewer').open"))
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 1 of 2")
                self.assertEqual(evaluate("location.hash"), "#image-0001")
                evaluate("new Promise(resolve=>{window.addEventListener('popstate',()=>resolve(true),{once:true});history.forward();})")
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 2 of 2")
                evaluate("document.querySelector('[data-viewer-action=previous]').click()")
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 1 of 2")
                evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}))")
                self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))
                self.assertEqual(evaluate("location.hash"), "")
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if evaluate("document.activeElement.matches('.gallery-viewer-trigger')"):
                        break
                    time.sleep(.02)
                self.assertTrue(evaluate("document.activeElement.matches('.gallery-viewer-trigger')"))
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if evaluate(f"Math.abs(window.scrollY - {start_scroll}) <= 1"):
                        break
                    time.sleep(.02)
                self.assertEqual(evaluate("window.scrollY"), start_scroll)

                # Invalid fragment does not open viewer; valid fragment opens image 2 directly.
                evaluate("location.hash = '#image-nonexistent'")
                evaluate("new Promise(r => setTimeout(r, 40))")
                self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))
                evaluate("location.hash = '#story'")
                evaluate("new Promise(r => setTimeout(r, 40))")
                self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))
                evaluate("location.hash = '#image-0002'")
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if evaluate("document.getElementById('gallery-viewer').open"):
                        break
                    time.sleep(.02)
                self.assertTrue(evaluate("document.getElementById('gallery-viewer').open"))
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__status').textContent"),
                                 "Image 2 of 2")
                evaluate("document.querySelector('[data-viewer-action=close]').click()")
                self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))

                # Test a missing derivative in the actual browser.
                # Do not modify or delete any real source image.
                evaluate(
                    "document.querySelectorAll('.gallery-viewer-trigger')[1]"
                    ".setAttribute('href', 'images/missing-for-test.jpg')"
                )
                evaluate(
                    "document.querySelectorAll('.gallery-viewer-trigger')[1]"
                    ".click()"
                )
                self.assertTrue(evaluate(
                    "new Promise(resolve => {"
                    "const start=Date.now();"
                    "function poll(){"
                    "const f=document.querySelector('.gallery-viewer__feedback');"
                    "if(f && f.textContent==='Unable to load this image.')"
                    "return resolve(true);"
                    "if(Date.now()-start>4000)return resolve(false);"
                    "setTimeout(poll,20);"
                    "}poll();})"
                ), "Missing image did not show failure feedback")
                self.assertEqual(
                    evaluate(
                        "document.querySelector('.gallery-viewer__status')"
                        ".textContent"
                    ),
                    "Image 2 of 2",
                )

                # Previous must still work and clear the error.
                evaluate(
                    "document.querySelector("
                    "'[data-viewer-action=previous]').click()"
                )
                recovered = evaluate(
                    "new Promise(resolve => {"
                    "const start=Date.now();"
                    "function poll(){"
                    "const img=document.querySelector('.gallery-viewer__image');"
                    "const f=document.querySelector('.gallery-viewer__feedback');"
                    "if(img.complete && img.naturalWidth===720 && f.hidden)"
                    "return resolve(true);"
                    "if(Date.now()-start>4000)return resolve(false);"
                    "setTimeout(poll,20);"
                    "}poll();})"
                )
                if not recovered:
                    state = evaluate(
                        "JSON.stringify({src:document.querySelector('.gallery-viewer__image').getAttribute('src'),"
                        "complete:document.querySelector('.gallery-viewer__image').complete,"
                        "nw:document.querySelector('.gallery-viewer__image').naturalWidth,"
                        "fbHidden:document.querySelector('.gallery-viewer__feedback').hidden,"
                        "fb:document.querySelector('.gallery-viewer__feedback').textContent,"
                        "status:document.querySelector('.gallery-viewer__status').textContent})"
                    )
                    self.fail(f"Viewer did not recover after missing image: {state}")

                evaluate(
                    "document.querySelector("
                    "'[data-viewer-action=close]').click()"
                )
                evaluate(
                    "document.querySelectorAll('.gallery-viewer-trigger')[1]"
                    ".setAttribute('href', 'images/0002.jpg')"
                )

                command("Emulation.setDeviceMetricsOverride", {
                    "width": 390, "height": 844, "deviceScaleFactor": 1,
                    "mobile": True,
                })
                self.assertTrue(evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
                geometry = json.loads(evaluate(
                    "JSON.stringify((() => { const image = document.querySelector('.photograph img'); "
                    "const rect = image.getBoundingClientRect(); return {width: rect.width, "
                    "height: rect.height, naturalWidth: image.naturalWidth, "
                    "scrollWidth: document.documentElement.scrollWidth}; })())"))
                self.assertGreater(geometry["width"], 0)
                self.assertAlmostEqual(geometry["width"] / geometry["height"], 1.5, places=2)
                self.assertLessEqual(geometry["scrollWidth"], 390)
                evaluate("window.scrollTo(0, 0)")
                mobile_path = save_screenshot("gallery-mobile.png")
                evaluate("document.querySelectorAll('.gallery-viewer-trigger')[1].click()")
                self.assertTrue(evaluate("document.getElementById('gallery-viewer').open"))
                self.assertTrue(evaluate("document.querySelector('.gallery-viewer__image').naturalWidth === 720"))
                self.assertEqual(evaluate("document.querySelector('.gallery-viewer__image').style.getPropertyValue('--gallery-viewer-zoom')"), "1")
                mobile_viewer_path = save_screenshot("gallery-mobile-viewer.png")
                evaluate("document.querySelector('[data-viewer-action=close]').click()")
                self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))
                evaluate("0")
                # The test intentionally requests one nonexistent image.
                # Chrome must report that missing resource, while all other
                # browser errors remain prohibited.
                expected_missing = []
                unexpected_errors = []

                for event in browser_errors:
                    entry = event.get("params", {}).get("entry", {})
                    if (
                        event.get("method") == "Log.entryAdded"
                        and entry.get("source") == "network"
                        and entry.get("level") == "error"
                        and entry.get("url", "").endswith(
                            "/images/missing-for-test.jpg"
                        )
                        and "ERR_FILE_NOT_FOUND" in entry.get("text", "")
                    ):
                        expected_missing.append(event)
                    else:
                        unexpected_errors.append(event)

                self.assertEqual(
                    len(expected_missing), 1,
                    "Expected exactly one browser error for the "
                    "deliberately missing image: " + repr(browser_errors),
                )
                self.assertEqual(
                    unexpected_errors, [],
                    "Unexpected browser errors: " + repr(unexpected_errors),
                )
                print(f"BROWSER_SCREENSHOT_DESKTOP={desktop_path}")
                print(f"BROWSER_SCREENSHOT_DESKTOP_VIEWER={desktop_viewer_path}")
                print(f"BROWSER_SCREENSHOT_MOBILE={mobile_path}")
                print(f"BROWSER_SCREENSHOT_MOBILE_VIEWER={mobile_viewer_path}")
            finally:
                if websocket is not None:
                    websocket.close()
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if process.stderr:
                    process.stderr.close()

    def test_g3_g4_branding_metadata_downloads_and_theme_toggle_in_browser(self):
        """Verify G3 branding/portfolio and G4 metadata/downloads/theme switching in real Chrome."""
        import re
        from kim_preview import identity
        from kim_story_publication import (
            StoryCollection, StoryElement, make_document,
            prepare_publication, publish_prepared,
        )

        with tempfile.TemporaryDirectory(prefix="kimng-g3g4-browser-") as temp:
            root = Path(temp)
            src_dir = root / "sources"
            src_dir.mkdir()
            img1 = src_dir / "portrait.jpg"
            img2 = src_dir / "landscape.jpg"
            logo = src_dir / "studio-logo.png"

            for path, dims, color, fmt in (
                (img1, (480, 640), 0xff2f5d8c, "JPEG"),
                (img2, (720, 480), 0xff8c5d2f, "JPEG"),
                (logo, (180, 64), 0xff1f3b5c, "PNG"),
            ):
                qimg = QImage(dims[0], dims[1], QImage.Format_ARGB32 if fmt == "PNG" else QImage.Format_RGB32)
                qimg.fill(color)
                self.assertTrue(qimg.save(str(path), fmt))

            has_exiftool = bool(shutil.which("exiftool"))
            if has_exiftool:
                subprocess.run([
                    "exiftool", "-overwrite_original",
                    "-Make=Nikon", "-Model=Nikon Z 6", "-LensModel=NIKKOR Z 50mm f/1.8 S",
                    "-FocalLength=50 mm", "-FNumber=2.8", "-ExposureTime=1/250", "-ISO=400",
                    "-SerialNumber=SECRET-SN-77777", "-OwnerName=Private Photographer",
                    "-GPSLatitude=48.8566", "-GPSLongitude=2.3522",
                    "-GPSLatitudeRef=N", "-GPSLongitudeRef=E",
                    str(img1),
                ], check=True, capture_output=True)

            elems = [
                StoryElement(kind="image", id="e1", source=str(img1), heading="Harbor Portrait",
                             caption="Morning fog at the pier.", description="A narrative paragraph kept intact."),
                StoryElement(kind="image", id="e2", source=str(img2), heading="Coastline View",
                             caption="Open sea.", description="Second narrative paragraph."),
            ]
            id_map = {str(img1): identity(str(img1)), str(img2): identity(str(img2))}
            collections = (
                StoryCollection("c1", "Portraits", ("e1",), description="Studio portraits", cover_image_id="e1"),
                StoryCollection("c2", "Landscapes", ("e2",), description="Coastal studies"),
            )

            # 1. Plain gallery with all G3/G4 options disabled
            plain_doc = make_document("Plain Gallery", "No extras.", elems, style="modern",
                                      hide_filenames=True, source_identities=id_map)
            plain_prep = prepare_publication(plain_doc, str(root / "ws-plain"))
            plain_site = root / "pub-plain"
            publish_prepared(plain_prep, str(plain_site))

            # 2. Branded multipage portfolio + G4 metadata, downloads, theme toggle
            full_doc = make_document(
                "North Light Portfolio", "Selected works.", elems,
                style="dramatic", hide_filenames=True, show_captions=True,
                source_identities=id_map, collections=collections,
                website_structure="multiple-pages",
                portfolio_cover_image_id="e2",
                photographer_name="North Light Studio",
                copyright_notice="© 2026 North Light Studio",
                website_url="https://studio.example.com/work",
                logo_source=str(logo), logo_source_identity=identity(str(logo)),
                show_photo_metadata=True, allow_downloads=True, allow_theme_toggle=True,
            )
            full_prep = prepare_publication(full_doc, str(root / "ws-full"))
            full_site = root / "pub-full"
            publish_prepared(full_prep, str(full_site))

            download_dir = root / "downloads"
            download_dir.mkdir()
            profile = root / "chrome-profile"
            process = subprocess.Popen(
                [self.chrome, "--headless=new", "--disable-gpu", "--no-first-run",
                 "--disable-background-networking", "--disable-sync",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                 "--remote-allow-origins=http://localhost",
                 f"--user-data-dir={profile}", "about:blank"],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            websocket = None
            try:
                endpoint_file = profile / "DevToolsActivePort"
                deadline = time.monotonic() + 12
                while not endpoint_file.exists() and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertTrue(endpoint_file.exists(), "Chrome did not create DevToolsActivePort")
                port = endpoint_file.read_text(encoding="utf-8").splitlines()[0]
                tabs = json.loads(urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2).read())
                target = next(tab for tab in tabs if tab.get("type") == "page")
                websocket = websocket_connect(
                    target["webSocketDebuggerUrl"], origin="http://localhost", open_timeout=5)

                next_id = 0
                browser_errors = []
                requested_urls = []

                def command(method, params=None):
                    nonlocal next_id
                    next_id += 1
                    request_id = next_id
                    websocket.send(json.dumps({"id": request_id, "method": method, "params": params or {}}))
                    while True:
                        response = json.loads(websocket.recv(timeout=10))
                        if response.get("id") == request_id:
                            if "error" in response:
                                raise RuntimeError(response["error"])
                            return response.get("result", {})
                        m = response.get("method")
                        if m == "Network.requestWillBeSent":
                            url = response.get("params", {}).get("request", {}).get("url", "")
                            if url:
                                requested_urls.append(url)
                        elif (m == "Runtime.exceptionThrown"
                              or (m == "Log.entryAdded"
                                  and response.get("params", {}).get("entry", {}).get("level") == "error")):
                            browser_errors.append(response)

                def evaluate(expression):
                    result = command("Runtime.evaluate", {
                        "expression": expression, "returnByValue": True, "awaitPromise": True,
                    })
                    remote = result.get("result", {})
                    if remote.get("exceptionDetails"):
                        raise RuntimeError(f"JavaScript evaluation failed: {remote['exceptionDetails']}")
                    return remote.get("value")

                def navigate_and_wait(url):
                    command("Page.navigate", {"url": url})
                    end = time.monotonic() + 8
                    while time.monotonic() < end:
                        if evaluate("document.readyState === 'complete'"):
                            break
                        time.sleep(.05)
                    self.assertTrue(evaluate("document.readyState === 'complete'"))

                def parse_luma(rgb_str):
                    nums = [int(x) for x in re.findall(r"\d+", rgb_str)[:3]]
                    return 0.2126 * nums[0] + 0.7152 * nums[1] + 0.0722 * nums[2]

                command("Page.enable")
                command("Runtime.enable")
                command("Log.enable")
                command("Network.enable")
                command("Page.setDownloadBehavior", {
                    "behavior": "allow", "downloadPath": str(download_dir),
                })
                command("Emulation.setDeviceMetricsOverride", {
                    "width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False,
                })

                # Check plain gallery: no branding, no metadata, no downloads, no theme toggle
                navigate_and_wait(plain_site.joinpath("index.html").as_uri())
                self.assertEqual(evaluate("document.querySelectorAll('.site-brand, .site-brand-footer, .portfolio-cover, .photo-metadata, .image-download-link, #theme-toggle').length"), 0)

                # Check branded multipage portfolio landing page
                navigate_and_wait(full_site.joinpath("index.html").as_uri())
                self.assertTrue(evaluate("const i=document.querySelector('.portfolio-cover img'); Boolean(i && i.complete && i.naturalWidth > 0 && i.getAttribute('src') === 'images/0002.jpg')"))
                self.assertTrue(evaluate("const l=document.querySelector('.brand-logo'); Boolean(l && l.complete && l.naturalWidth > 0 && l.getAttribute('src') === 'assets/logo.png')"))
                self.assertEqual(evaluate("Array.from(document.querySelectorAll('.collection-card-count')).map(e => e.textContent)"), ["1 image", "1 image"])
                self.assertEqual(evaluate("document.querySelector('.brand-name').textContent"), "North Light Studio")
                self.assertEqual(evaluate("document.querySelector('.brand-footer-copyright').textContent"), "© 2026 North Light Studio")
                self.assertEqual(evaluate("document.querySelector('.brand-website').getAttribute('href')"), "https://studio.example.com/work")

                # Navigate to collection page: verify consistent branding, metadata, downloads, theme toggle
                navigate_and_wait(full_site.joinpath("collection-portraits.html").as_uri())
                self.assertEqual(evaluate("document.querySelector('.brand-name').textContent"), "North Light Studio")
                self.assertTrue(evaluate("const l=document.querySelector('.brand-logo'); Boolean(l && l.complete && l.naturalWidth > 0)"))
                self.assertEqual(evaluate("document.querySelector('.brand-website').getAttribute('href')"), "https://studio.example.com/work")

                # Photographic metadata check (captions and prose preserved; prohibited tags absent)
                page_text = evaluate("document.body.innerText")
                self.assertIn("Morning fog at the pier.", page_text)
                self.assertIn("A narrative paragraph kept intact.", page_text)
                if has_exiftool:
                    self.assertIn("Nikon Z 6", page_text)
                    self.assertIn("NIKKOR Z 50mm f/1.8 S", page_text)
                    self.assertNotIn("SECRET-SN-77777", page_text)
                    self.assertNotIn("Private Photographer", page_text)
                    self.assertNotIn("48.8566", page_text)

                # Download check: serve published folder over disposable localhost HTTP
                # (Chrome restricts <a download> on file:// origins) and verify real browser download
                from functools import partial
                from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
                import threading

                class _QuietHandler(SimpleHTTPRequestHandler):
                    def log_message(self, *_args): pass
                    def do_GET(self):
                        if self.path == "/favicon.ico":
                            self.send_response(204)
                            self.end_headers()
                            return
                        super().do_GET()

                server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(full_site)))
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                try:
                    local_base = f"http://127.0.0.1:{server.server_address[1]}"
                    navigate_and_wait(f"{local_base}/collection-portraits.html")
                    self.assertEqual(evaluate("document.querySelector('.image-download-link').getAttribute('href')"), "images/0001.jpg")
                    evaluate("document.querySelector('.image-download-link').click()")
                    time.sleep(.25)
                    self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))
                    downloaded = download_dir / "0001.jpg"
                    dl_deadline = time.monotonic() + 5
                    while not downloaded.is_file() and time.monotonic() < dl_deadline:
                        time.sleep(.05)
                    self.assertTrue(downloaded.is_file(), "Browser download did not create 0001.jpg")
                    self.assertEqual(downloaded.read_bytes(), (full_site / "images/0001.jpg").read_bytes())
                finally:
                    server.shutdown()
                    server.server_close()

                # Return to file:// to verify offline theme switching, storage fallback, and viewer
                navigate_and_wait(full_site.joinpath("collection-portraits.html").as_uri())

                # Theme switching: initial dark -> click to light -> keyboard back to dark -> storage failure resilient
                self.assertEqual(evaluate("document.body.dataset.visitorTheme"), "dark")
                dark_bg = parse_luma(evaluate("getComputedStyle(document.body).backgroundColor"))
                dark_fg = parse_luma(evaluate("getComputedStyle(document.body).color"))
                self.assertLess(dark_bg, 60)
                self.assertGreater(dark_fg, 180)

                evaluate("document.getElementById('theme-toggle').click()")
                self.assertEqual(evaluate("document.body.dataset.visitorTheme"), "light")
                light_bg = parse_luma(evaluate("getComputedStyle(document.body).backgroundColor"))
                light_fg = parse_luma(evaluate("getComputedStyle(document.body).color"))
                self.assertGreater(light_bg, 200)
                self.assertLess(light_fg, 60)

                # Keyboard activation (focus + Enter via DevTools Input.dispatchKeyEvent)
                evaluate("document.getElementById('theme-toggle').focus()")
                command("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Enter", "code": "Enter", "text": "\r", "windowsVirtualKeyCode": 13})
                command("Input.dispatchKeyEvent", {"type": "char", "key": "Enter", "code": "Enter", "text": "\r", "windowsVirtualKeyCode": 13})
                command("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                self.assertEqual(evaluate("document.body.dataset.visitorTheme"), "dark")

                # Unavailable browser storage handling
                evaluate("Object.defineProperty(window, 'localStorage', { configurable: true, get() { throw new DOMException('Blocked', 'SecurityError'); } }); true")
                evaluate("document.getElementById('theme-toggle').click()")
                self.assertEqual(evaluate("document.body.dataset.visitorTheme"), "light")

                # Existing viewer still opens and closes cleanly after theme switching
                evaluate("document.querySelector('.gallery-viewer-trigger').click()")
                self.assertTrue(evaluate("document.getElementById('gallery-viewer').open"))
                evaluate("document.querySelector('[data-viewer-action=close]').click()")
                self.assertFalse(evaluate("document.getElementById('gallery-viewer').open"))

                # Desktop & mobile overflow check
                self.assertLessEqual(evaluate("document.documentElement.scrollWidth"), evaluate("document.documentElement.clientWidth"))
                command("Emulation.setDeviceMetricsOverride", {
                    "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True,
                })
                self.assertLessEqual(evaluate("document.documentElement.scrollWidth"), evaluate("document.documentElement.clientWidth"))

                # Zero automatic external network requests (only disposable 127.0.0.1 download server allowed)
                remote_requests = [
                    u for u in requested_urls
                    if u.startswith(("http://", "https://")) and not u.startswith("http://127.0.0.1:")
                ]
                self.assertEqual(remote_requests, [], f"Unexpected automatic external requests: {remote_requests}")
                self.assertEqual(browser_errors, [], f"Unexpected browser errors: {browser_errors}")
            finally:
                if websocket is not None:
                    websocket.close()
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if process.stderr:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
