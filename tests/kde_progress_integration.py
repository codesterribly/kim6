#!/usr/bin/env python3
"""Exercise actual native Qt progress widgets in a KDE graphical session.

Run explicitly in the desktop session, not with the offscreen platform.
Only widgets and workers owned by this test are manipulated.
"""

import os
import sys
import unittest

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    raise SystemExit("A graphical session is required.")

if os.environ.get("QT_QPA_PLATFORM") in ("offscreen", "minimal"):
    raise SystemExit("The native KDE check requires a real Qt platform.")

# Select a real graphical platform before importing the unit-test
# module, which otherwise defaults to the offscreen backend.
if not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = (
        "xcb" if os.environ.get("DISPLAY") else "wayland"
    )

from test_progress import ProgressTests

from PySide6.QtWidgets import QApplication


if __name__ == "__main__":
    app = QApplication.instance() or QApplication([])
    platform = app.platformName()

    if platform in ("offscreen", "minimal"):
        raise SystemExit("The selected Qt platform is not graphical.")

    print("Native Qt platform:", platform, flush=True)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        ProgressTests
    )

    result = unittest.TextTestRunner(verbosity=2).run(suite)

    if result.wasSuccessful():
        print("PASS: Native graphical progress lifecycle.")

    sys.exit(0 if result.wasSuccessful() else 1)
