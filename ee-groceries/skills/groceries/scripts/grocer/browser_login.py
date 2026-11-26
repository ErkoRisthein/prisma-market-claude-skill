"""Visible-browser login: opens the user's installed Chrome (own profile), waits for them to log in,
returns the session. Runs in a subprocess with Playwright (`uv run --with playwright`), so the main
CLI stays light, and tokens go straight to the state file instead of through the conversation.

The profile lives in the state dir, so "remember me" / trusted-device choices survive: the next login
of an expired session is often just opening the window.
"""
from __future__ import annotations

import json
import sys
import time

from .auth import BrowserLogin


def check_script(logged_in_js: str) -> str:
    return f"async () => {{ try {{ return !!(await ({logged_in_js})); }} catch (e) {{ return false; }} }}"


def _default_factory():
    from playwright.sync_api import sync_playwright
    return sync_playwright()


def run(login: BrowserLogin, profile_dir: str, timeout_s: int = 300, playwright_factory=None, poll_s: float = 2.0) -> dict:
    with (playwright_factory or _default_factory)() as pw:
        context = pw.chromium.launch_persistent_context(profile_dir, channel="chrome", headless=False, viewport=None)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(login.url, wait_until="domcontentloaded")
            check = check_script(login.logged_in_js)
            deadline = time.monotonic() + timeout_s
            ok = _safe_check(page, check)
            while not ok and time.monotonic() < deadline:
                page.wait_for_timeout(int(poll_s * 1000))
                ok = _safe_check(page, check)
            if not ok:
                return {"status": "timeout", "url": page.url}
            _banner(page)
            page.wait_for_timeout(2000)
            storage = page.evaluate("(keys) => Object.fromEntries(keys.map((k) => [k, localStorage.getItem(k)]))",
                                    login.storage_keys) if login.storage_keys else {}
            cookies = context.cookies(login.cookie_urls) if login.cookie_urls else []
            return {"status": "logged_in", "storage": storage, "cookies": cookies}
        finally:
            context.close()


BANNER = """() => {
  const el = document.createElement('div');
  el.textContent = '✓ Logged in. Saving the session for the grocery tool; this window closes by itself.';
  el.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;padding:14px;font:600 16px system-ui;'
    + 'background:#1a7f37;color:#fff;text-align:center;box-shadow:0 2px 8px rgba(0,0,0,.3)';
  document.body.appendChild(el);
  return true;
}"""


def _banner(page) -> None:
    try:
        page.evaluate(BANNER)
    except Exception:  # cosmetic only
        pass


def _safe_check(page, script: str) -> bool:
    try:
        return bool(page.evaluate(script))
    except Exception:  # navigation in progress (SSO redirects): try again on the next poll
        return False


def main() -> int:
    """`python -m grocer.browser_login` with {"login": {...}, "profile_dir": ..., "timeout_s": ...} on stdin."""
    job = json.load(sys.stdin)
    result = run(BrowserLogin(**job["login"]), job["profile_dir"], job.get("timeout_s", 300))
    json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
