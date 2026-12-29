# automation/page_interaction.py
"""
Safe Page Interaction Helpers for Permitted Websites.
- Enforces domain allowlisting (official partner / public tourism domains only).
- Detects CAPTCHA, anti-bot walls, and login gates and aborts immediately
  rather than attempting any bypass.
"""

import re
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse


PERMITTED_DOMAINS = {
    "rapido.bike",
    "m.uber.com",
    "uber.com",
    "book.olacabs.com",
    "olacabs.com",
    "openstreetmap.org",
    "en.wikipedia.org",
    "127.0.0.1",
    "localhost",
}

_ANTI_BOT_PATTERNS = re.compile(
    r"(verify you are human|captcha|recaptcha|hcaptcha|turnstile|access denied|cloudflare|please sign in to continue|log in to)",
    re.IGNORECASE,
)


def is_permitted_url(url: str, extra_domains: Optional[Iterable[str]] = None) -> bool:
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    allowed = set(PERMITTED_DOMAINS)
    if extra_domains:
        allowed.update(str(d).lower().lstrip(".") for d in extra_domains if d)
    return any(host == d or host.endswith("." + d) for d in allowed)


class SafePageInteractor:
    """Performs conservative, permitted Playwright page interactions with strict safety guards."""

    @staticmethod
    def check_for_blockers(page: Any) -> Optional[str]:
        """Inspects page title/body for CAPTCHA, auth gates, or anti-bot walls."""
        try:
            title = (page.title() or "").strip()
            snippet = (page.inner_text("body") or "")[:2000]
            combined = f"{title}\n{snippet}"
            m = _ANTI_BOT_PATTERNS.search(combined)
            if m:
                return f"Blocked or gated by website protection ({m.group(0)})."
        except Exception:
            pass
        return None

    @staticmethod
    def fill_if_visible(page: Any, selector: str, value: str, timeout_ms: int = 3000) -> bool:
        try:
            loc = page.locator(selector).first
            loc.wait_for(state="visible", timeout=timeout_ms)
            loc.fill(str(value or ""))
            return True
        except Exception:
            return False

    @staticmethod
    def click_if_visible(page: Any, selector: str, timeout_ms: int = 3000) -> bool:
        try:
            loc = page.locator(selector).first
            loc.wait_for(state="visible", timeout=timeout_ms)
            loc.click(timeout=timeout_ms)
            return True
        except Exception:
            return False

    @staticmethod
    def extract_visible_text_blocks(page: Any, selectors: List[str], limit: int = 10) -> List[str]:
        out: List[str] = []
        for sel in selectors:
            try:
                locs = page.locator(sel)
                count = min(limit, locs.count())
                for idx in range(count):
                    txt = re.sub(r"\s+", " ", (locs.nth(idx).inner_text() or "").strip())
                    if txt and txt not in out:
                        out.append(txt[:240])
            except Exception:
                continue
        return out[:limit]
