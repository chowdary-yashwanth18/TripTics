# automation/browser_controller.py
"""
Reusable Playwright Browser Automation Controller for TripTics.
Handles navigation, form interaction, search extraction, screenshot capture,
timeout guards, error logging, and guaranteed cleanup.
Strictly refuses CAPTCHA/auth/anti-bot bypasses or unpermitted domains.
"""

import logging
import os
import time
from typing import Any, Dict, List, Optional

from automation.browser_session import BrowserSessionManager
from automation.page_interaction import SafePageInteractor, is_permitted_url

logger = logging.getLogger("triptics.automation")


class BrowserAutomationController:
    """High-level Playwright controller for permitted travel automation workflows."""

    def __init__(self, session_manager: Optional[BrowserSessionManager] = None, headless: Optional[bool] = None, timeout_ms: int = 12000):
        self.session_manager = session_manager or BrowserSessionManager(headless=headless, default_timeout_ms=timeout_ms)
        self.default_timeout_ms = max(2000, int(timeout_ms or 12000))

    @staticmethod
    def is_runtime_available() -> bool:
        return BrowserSessionManager.is_available()

    def inspect_public_page(
        self,
        url: str,
        wait_selector: Optional[str] = None,
        extract_selectors: Optional[List[str]] = None,
        timeout_ms: Optional[int] = None,
        capture_screenshot_path: Optional[str] = None,
        extra_allowed_domains: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Opens a permitted public URL cleanly and extracts visible information without bypassing guards."""
        if not is_permitted_url(url, extra_domains=extra_allowed_domains):
            return {
                "success": False,
                "blocked": True,
                "error": f"URL '{url}' is outside the permitted TripTics browser automation allowlist.",
                "url": url,
            }

        if not self.is_runtime_available():
            return {
                "success": False,
                "runtime_missing": True,
                "error": "Playwright Chromium is not installed in this Python environment.",
                "url": url,
            }

        t_ms = int(timeout_ms or self.default_timeout_ms)
        ctx = None
        started = time.time()
        try:
            ctx = self.session_manager.new_context()
            page = ctx.new_page()
            page.set_default_timeout(t_ms)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=t_ms)
            http_status = resp.status if resp else None

            blocker = SafePageInteractor.check_for_blockers(page)
            if blocker:
                return {
                    "success": False,
                    "blocked": True,
                    "http_status": http_status,
                    "error": blocker,
                    "url": page.url,
                    "title": page.title(),
                }

            if wait_selector:
                try:
                    page.locator(wait_selector).first.wait_for(state="visible", timeout=min(5000, t_ms))
                except Exception:
                    pass

            extracted = []
            if extract_selectors:
                extracted = SafePageInteractor.extract_visible_text_blocks(page, extract_selectors)

            screenshot_saved = None
            if capture_screenshot_path:
                os.makedirs(os.path.dirname(os.path.abspath(capture_screenshot_path)), exist_ok=True)
                page.screenshot(path=capture_screenshot_path, full_page=False)
                screenshot_saved = capture_screenshot_path

            return {
                "success": True,
                "blocked": False,
                "http_status": http_status,
                "url": page.url,
                "title": (page.title() or "").strip(),
                "extracted": extracted,
                "screenshot_path": screenshot_saved,
                "elapsed_ms": int((time.time() - started) * 1000),
            }
        except Exception as exc:
            logger.warning("Playwright inspect_public_page failed for %s: %s", url, exc)
            return {
                "success": False,
                "blocked": False,
                "error": f"Browser automation error: {exc}",
                "url": url,
                "elapsed_ms": int((time.time() - started) * 1000),
            }
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass

    def run_search_workflow(
        self,
        url: str,
        form_steps: Optional[List[Dict[str, str]]] = None,
        submit_selector: Optional[str] = None,
        result_selectors: Optional[List[str]] = None,
        timeout_ms: Optional[int] = None,
        extra_allowed_domains: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Executes a permitted multi-step search form fill & extraction workflow."""
        if not is_permitted_url(url, extra_domains=extra_allowed_domains):
            return {
                "success": False,
                "blocked": True,
                "error": f"URL '{url}' is not permitted for automated form interaction.",
                "url": url,
            }
        if not self.is_runtime_available():
            return {
                "success": False,
                "runtime_missing": True,
                "error": "Playwright Chromium is not installed.",
                "url": url,
            }

        t_ms = int(timeout_ms or self.default_timeout_ms)
        ctx = None
        try:
            ctx = self.session_manager.new_context()
            page = ctx.new_page()
            page.set_default_timeout(t_ms)
            page.goto(url, wait_until="domcontentloaded", timeout=t_ms)

            blocker = SafePageInteractor.check_for_blockers(page)
            if blocker:
                return {"success": False, "blocked": True, "error": blocker, "url": page.url}

            filled = []
            for step in (form_steps or []):
                sel = step.get("selector") or ""
                val = step.get("value") or ""
                if sel and SafePageInteractor.fill_if_visible(page, sel, val, timeout_ms=min(4000, t_ms)):
                    filled.append(sel)

            if submit_selector:
                SafePageInteractor.click_if_visible(page, submit_selector, timeout_ms=min(4000, t_ms))
                page.wait_for_timeout(800)

            blocker_after = SafePageInteractor.check_for_blockers(page)
            if blocker_after:
                return {"success": False, "blocked": True, "error": blocker_after, "url": page.url}

            extracted = SafePageInteractor.extract_visible_text_blocks(page, result_selectors or ["body"])
            return {
                "success": True,
                "blocked": False,
                "url": page.url,
                "title": (page.title() or "").strip(),
                "filled_selectors": filled,
                "extracted": extracted,
            }
        except Exception as exc:
            logger.warning("Playwright run_search_workflow error for %s: %s", url, exc)
            return {"success": False, "error": f"Workflow error: {exc}", "url": url}
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass

    def close(self) -> None:
        self.session_manager.close()
