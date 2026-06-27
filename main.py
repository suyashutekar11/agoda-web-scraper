"""
Entry point for the packaged .exe. Launches the Tkinter GUI.
When running as a frozen PyInstaller build, points Playwright at the
browser binaries bundled alongside the exe instead of the normal
per-user cache location, which will not exist on the target machine.
"""

import os
import sys


def _configure_bundled_playwright_browser_path():
    if getattr(sys, "frozen", False):
        base_dir = sys._MEIPASS if hasattr(sys, "_MEIPASS") else os.path.dirname(sys.executable)
        bundled_browsers = os.path.join(base_dir, "ms-playwright")
        if os.path.isdir(bundled_browsers):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = bundled_browsers


_configure_bundled_playwright_browser_path()

from gui_app import main

if __name__ == "__main__":
    main()
