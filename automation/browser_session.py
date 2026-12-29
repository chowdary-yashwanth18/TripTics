# automation/browser_session.py
"""
Playwright Chromium Browser Session Manager.
- Lazy initialization so Flask & laptops pay zero RAM/CPU cost unless needed.
- Configurable headless/visible mode and timeouts.
- Thread-safe cleanup (`close()`) and automatic context recycling.
- Never launches unnecessary browsers if Playwright/Chromium is unavailable.
"""

import logging
import os
import threading
from typing import Any, Optional

logger = logging.getLogger("triptics.automation")

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    sync_playwright = None
    PLAYWRIGHT_AVAILABLE = False


class BrowserSessionManager:
    """Manages reusable Chromium browser instances cleanly with safe teardown."""

    def __init__(self, headless: Optional[bool] = None, default_timeout_ms: int = 12000):
        env_headless = os.environ.get("PLAYWRIGHT_HEADLESS", "1").strip().lower()
        self.headless = (env_headless not in ("0", "false", "no")) if headless is None else bool(headless)
        self.default_timeout_ms = max(2000, int(default_timeout_ms or 12000))
        self._lock = threading.Lock()
        self._pw: Any = None
        self._browser: Any = None

    @staticmethod
    def is_available() -> bool:
        return PLAYWRIGHT_AVAILABLE

    def get_browser(self) -> Any:
        if not PLAYWRIGHT_AVAILABLE:
            raise RuntimeError("Playwright Python package is not installed (`pip install playwright` + `python -m playwright install chromium`).")
        with self._lock:
            if self._browser is None:
                self._pw = sync_playwright().start()
                self._browser = self._pw.chromium.launch(
                    headless=self.headless,
                    args=["--disable-dev-shm-usage", "--no-sandbox"],
                )
            return self._browser

    def new_context(self, viewport: Optional[dict] = None) -> Any:
        browser = self.get_browser()
        ctx = browser.new_context(viewport=viewport or {"width": 1280, "height": 800})
        ctx.set_default_timeout(self.default_timeout_ms)
        return ctx

    def close(self) -> None:
        with self._lock:
            try:
                if self._browser is not None:
                    self._browser.close()
            except Exception as exc:
                logger.warning("Error closing Chromium browser: %s", exc)
            finally:
                self._browser = None
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception as exc:
                logger.warning("Error stopping Playwright runtime: %s", exc)
            finally:
                self._pw = None
