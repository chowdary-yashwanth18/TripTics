# automation/__init__.py
"""Permitted Playwright browser automation package for TripTics."""

from automation.browser_controller import BrowserAutomationController
from automation.browser_session import BrowserSessionManager
from automation.page_interaction import SafePageInteractor

__all__ = [
    "BrowserAutomationController",
    "BrowserSessionManager",
    "SafePageInteractor",
]
