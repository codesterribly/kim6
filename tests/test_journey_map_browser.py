"""Offline geographic map qualification using real Chrome."""

import json
import shutil
import subprocess
import tempfile
import time
import unittest

from pathlib import Path
from urllib.request import urlopen

from kim_journey_html import (
    JOURNEY_CSS,
    JourneyPresentation,
    render_journey_map,
)
from kim_journey_publication import (
    GeographicPrivacy,
    geographic_dataset,
)
from kim_statistics import Observation

try:
    from websockets.sync.client import connect
except ImportError:
    connect = None


class JourneyMapBrowserTests(unittest.TestCase):

    def test_large_offline_map_navigation(self):
        chrome = shutil.which("google-chrome")

        if not chrome or connect is None:
            self.skipTest(
                "DEPENDENCY_MISSING: Chrome or websockets"
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            thumbs = root / "thumbs"
            thumbs.mkdir()

            from PIL import Image

            Image.new(
                "RGB", (80, 60), "blue"
            ).save(thumbs / "preview.jpg")

            observations = tuple(
                Observation(
                    f"/private/source-{index}.jpg",
                    {},
                    {
                        "position": (
                            40 + (index // 100)*.025,
                            -74 + (index % 100)*.025,
                        ),
                        "gps_state": "coordinates",
                    },
                    {},
                    (),
                    None,
                )
                for index in range(10000)
            )

            dataset = geographic_dataset(
                observations,
                GeographicPrivacy(coordinates="reduced"),
            )

            presentation = JourneyPresentation(
                dataset,
                image_links=tuple(
                    (image.identifier,f"element-{index}")
                    for index,image in enumerate(dataset.images)
                ),
                thumbnail_assets=tuple(
                    (f"element-{index}","thumbs/preview.jpg")
                    for index in range(len(dataset.images))
                ),
            )

            started = time.monotonic()

            markup = render_journey_map(presentation)

            print(
                "10,000-location HTML preparation:",
                f"{time.monotonic()-started:.3f}s",
                f"({len(markup.encode()):,} bytes)",
            )

            self.assertLessEqual(
                markup.count("<image href="),72
            )

            self.assertNotIn("/private/",markup)

            page = root / "index.html"

            page.write_text(
                '<!doctype html><html><head>'
                '<meta charset="utf-8">'
                '<meta name="viewport" '
                'content="width=device-width,initial-scale=1">'
                '<style>'
                'body{margin:20px;font:14px sans-serif}'
                '.journey-map{display:block;width:100%;height:auto}'
                + JOURNEY_CSS
                + '</style></head><body>'
                + markup
                + '</body></html>',
                encoding="utf-8",
            )

            profile = root / "chrome-profile"

            process = subprocess.Popen(
                [
                    chrome,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--disable-background-networking",
                    "--disable-sync",
                    "--remote-debugging-address=127.0.0.1",
                    "--remote-debugging-port=0",
                    "--remote-allow-origins=http://localhost",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            websocket = None

            try:
                endpoint = profile / "DevToolsActivePort"

                deadline = time.monotonic()+15

                while not endpoint.exists():
                    self.assertIsNone(
                        process.poll(),
                        "Chrome exited before DevTools startup",
                    )

                    self.assertLess(
                        time.monotonic(),deadline,
                        "Chrome DevTools startup timed out",
                    )

                    time.sleep(.05)

                port = endpoint.read_text().splitlines()[0]

                with urlopen(
                    f"http://127.0.0.1:{port}/json/list",
                    timeout=5,
                ) as response:
                    tabs = json.load(response)

                target = next(
                    tab for tab in tabs
                    if tab.get("type") == "page"
                )

                websocket = connect(
                    target["webSocketDebuggerUrl"],
                    origin="http://localhost",
                    max_size=32*1024*1024,
                    open_timeout=5,
                )

                serial = 0
                external = []
                exceptions = []

                def command(method,params=None):
                    nonlocal serial
                    serial += 1

                    websocket.send(json.dumps({
                        "id":serial,
                        "method":method,
                        "params":params or {},
                    }))

                    while True:
                        message = json.loads(
                            websocket.recv(timeout=20)
                        )

                        if message.get("method") == (
                            "Network.requestWillBeSent"
                        ):
                            url = message["params"]["request"]["url"]

                            if url.startswith(("http:","https:")):
                                external.append(url)

                        if message.get("method") == (
                            "Runtime.exceptionThrown"
                        ):
                            exceptions.append(message["params"])

                        if message.get("id") != serial:
                            continue

                        self.assertNotIn("error",message)
                        return message.get("result",{})

                def evaluate(expression):
                    result = command("Runtime.evaluate",{
                        "expression":expression,
                        "returnByValue":True,
                        "awaitPromise":True,
                    })

                    self.assertNotIn(
                        "exceptionDetails",result
                    )

                    return result["result"].get("value")

                def settle():
                    evaluate(
                        "new Promise(resolve=>requestAnimationFrame("
                        "()=>requestAnimationFrame(()=>resolve(true))))"
                    )

                def state():
                    return evaluate("""(() => {
                        const map = document.querySelector(
                            ".journey-map"
                        );

                        const markers = Array.from(
                            map.querySelectorAll(
                                ".journey-active-markers > a"
                            )
                        );

                        return {
                            markers:markers.length,
                            images:map.querySelectorAll("image").length,
                            count:markers.reduce(
                                (sum,marker)=>sum+
                                Number(marker.dataset.count),0
                            ),
                            view:map.getAttribute("viewBox")
                        };
                    })()""")

                command("Runtime.enable")
                command("Network.enable")
                command("Page.enable")

                command(
                    "Network.setBlockedURLs",
                    {"urls":["http://*","https://*"]},
                )

                command("Emulation.setDeviceMetricsOverride",{
                    "width":1280,
                    "height":900,
                    "deviceScaleFactor":1,
                    "mobile":False,
                })

                started = time.monotonic()

                command("Page.navigate",{
                    "url":page.as_uri(),
                })

                deadline = time.monotonic()+30

                while True:
                    ready = evaluate(
                        'document.readyState==="complete" && '
                        '!!document.querySelector(".journey-active-markers a")'
                    )

                    if ready:
                        break

                    self.assertLess(
                        time.monotonic(),deadline,
                        "Map initialization timed out",
                    )

                    time.sleep(.05)

                settle()

                initial = state()

                self.assertEqual(initial["count"],10000)
                self.assertLess(initial["markers"],500)
                self.assertLessEqual(initial["images"],72)

                print(
                    "Initial browser rendering:",
                    f"{time.monotonic()-started:.3f}s",
                    initial,
                )

                evaluate("""
                    document.querySelector(
                        '[data-action="zoom-in"]'
                    ).click()
                """)

                settle()

                zoomed = state()

                self.assertNotEqual(
                    zoomed["view"],initial["view"]
                )

                self.assertLessEqual(zoomed["images"],72)

                evaluate("""
                    document.querySelector(
                        '[data-action="fit"]'
                    ).click()
                """)

                settle()

                self.assertEqual(
                    state()["count"],10000
                )

                # Activate a multi-location marker and verify
                # its location inventory opens.
                evaluate("""
                    (() => {
                        const marker = Array.from(
                            document.querySelectorAll(
                                ".journey-active-markers a"
                            )
                        ).find(item =>
                            Number(item.dataset.count)>1
                        );

                        marker.dispatchEvent(new MouseEvent(
                            "click",{
                                bubbles:true,
                                cancelable:true
                            }
                        ));
                    })()
                """)

                self.assertTrue(evaluate("""
                    document.querySelector(
                        ".journey-visible-group"
                    ).open
                """))

                self.assertGreater(
                    evaluate("""
                        document.querySelectorAll(
                            ".journey-visible-group li"
                        ).length
                    """),
                    0,
                )

                # Exercise repeated zoom and keyboard pan
                # while recording browser frame-settlement time.
                timings = []

                for index in range(20):
                    started = time.monotonic()

                    evaluate("""
                        (() => {
                            const map = document.querySelector(
                                ".journey-map"
                            );

                            map.focus();

                            map.dispatchEvent(new KeyboardEvent(
                                "keydown",{
                                    key:"ArrowRight",
                                    bubbles:true,
                                    cancelable:true
                                }
                            ));
                        })()
                    """)

                    settle()

                    timings.append(
                        1000*(time.monotonic()-started)
                    )

                    self.assertLessEqual(
                        state()["images"],72
                    )

                print(
                    "20 pan updates, median:",
                    f"{sorted(timings)[len(timings)//2]:.1f} ms",
                )

                command("Emulation.setDeviceMetricsOverride",{
                    "width":390,
                    "height":844,
                    "deviceScaleFactor":1,
                    "mobile":True,
                })

                evaluate("""
                    document.querySelector(
                        '[data-action="fit"]'
                    ).click()
                """)

                settle()

                mobile = state()

                self.assertEqual(mobile["count"],10000)

                self.assertLess(
                    mobile["markers"],initial["markers"]
                )

                self.assertLessEqual(mobile["images"],72)

                print("Mobile marker admission:",mobile)

                self.assertEqual(external,[])
                self.assertEqual(exceptions,[])

                print("PASS: No external network requests")
                print("PASS: No browser JavaScript exceptions")

            finally:
                if websocket is not None:
                    websocket.close()

                process.terminate()

                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
