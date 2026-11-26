"""Log in once in a real browser, then use the session over plain HTTP.

Every supported shop protects its login (reCAPTCHA, Smart-ID redirects, device fingerprints),
so the login itself happens in the Playwright browser where the user types their own ID code or
password. The generated code only watches for the logged-in state and then reads the session:
tokens from localStorage and cookies, including httpOnly ones, which page JavaScript cannot see.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from .models import BrowserStep

LOGIN_TIMEOUT_MS = 240_000


@dataclass
class BrowserLogin:
    url: str                                  # page to open
    logged_in_js: str                         # JS expression, truthy once logged in (runs in the page)
    storage_keys: list = field(default_factory=list)
    cookie_urls: list = field(default_factory=list)
    cookie_names: list = field(default_factory=list)   # empty = all cookies for cookie_urls
    hint: str = ""                            # what the user should do on the page
    stay_on_hosts: list = field(default_factory=list)  # don't navigate away from these (login in progress, SSO)


def login_step(store_id: str, store_name: str, login: BrowserLogin) -> BrowserStep:
    stay = login.stay_on_hosts or [urlsplit(login.url).hostname.removeprefix("www.")]
    cookie_read = (f"(await page.context().cookies({json.dumps(login.cookie_urls)}))"
                   if login.cookie_urls else "[]")
    code = f"""async (page) => {{
  const stay = {json.dumps(stay)};
  const host = (() => {{ try {{ return new URL(page.url()).hostname; }} catch (e) {{ return ''; }} }})();
  if (!stay.some((h) => host === h || host.endsWith('.' + h))) {{
    await page.goto({json.dumps(login.url)}, {{ waitUntil: 'domcontentloaded' }});
  }}
  const loggedIn = async () => page.evaluate(() => {{ try {{ return !!({login.logged_in_js}); }} catch (e) {{ return false; }} }}).catch(() => false);
  const deadline = Date.now() + {LOGIN_TIMEOUT_MS};
  let ok = await loggedIn();
  while (!ok && Date.now() < deadline) {{
    await page.waitForTimeout(2000);
    ok = await loggedIn();
  }}
  if (!ok) return {{ status: 'timeout', url: page.url() }};
  await page.waitForTimeout(1500);
  const storage = await page.evaluate((keys) => Object.fromEntries(keys.map((k) => [k, localStorage.getItem(k)])), {json.dumps(login.storage_keys)}).catch(() => ({{}}));
  const names = {json.dumps(login.cookie_names)};
  const cookies = {cookie_read}.filter((c) => names.length === 0 || names.includes(c.name));
  return {{ status: 'logged_in', storage, cookies }};
}}"""
    why = (f"{store_name} login has to happen in a browser. Run this code with the Playwright MCP's "
           f"browser_run_code_unsafe (browser_run_code in older versions); it opens the login page and waits up to {LOGIN_TIMEOUT_MS // 60000} minutes. "
           f"The user logs in themselves{': ' + login.hint if login.hint else ''}. Never type their ID code or password.")
    return BrowserStep(why=why, url=login.url, playwright=code,
                       next=f"groceries auth {store_id} import '<the JSON result>'")


def _unwrap(value):
    if isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def import_session(state, transport, result, storage_map: dict) -> dict:
    """Save what the login code returned: mapped localStorage values to state, cookies to the jar."""
    if isinstance(result, str):
        result = json.loads(result)
    if result.get("status") != "logged_in":
        raise ValueError(f"Login was not completed ({result.get('status')}); run `auth login` again")
    saved = {}
    for key, value in (result.get("storage") or {}).items():
        if key in storage_map and value:
            saved[storage_map[key]] = _unwrap(value)
    if saved:
        state.update(**saved)
    cookies = result.get("cookies") or []
    for c in cookies:
        transport.set_cookie(c["name"], c["value"], c.get("domain") or "", c.get("path") or "/",
                             expires=int(c["expires"]) if c.get("expires", -1) and c.get("expires", -1) > 0 else None,
                             secure=bool(c.get("secure")))
    if cookies:
        transport.save()
        os.chmod(state.cookie_path, 0o600)
    return {"store": state.path.rsplit("/", 1)[-1].removesuffix(".json"), "logged_in": True,
            "saved": list(saved), "cookies": len(cookies)}


def run_visible_login(login: BrowserLogin, profile_dir: str, timeout_s: int = 300) -> dict:
    """Open the user's Chrome (own profile) via Playwright in a subprocess and wait for them to log in."""
    scripts = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(profile_dir, mode=0o700, exist_ok=True)
    job = json.dumps({"login": asdict(login), "profile_dir": profile_dir, "timeout_s": timeout_s})
    proc = subprocess.run(["uv", "run", "--quiet", "--no-project", "--with", "playwright", "python", "-m", "grocer.browser_login"],
                          input=job, capture_output=True, text=True, timeout=timeout_s + 180,
                          env={**os.environ, "PYTHONPATH": scripts})
    if proc.returncode != 0:
        raise RuntimeError(f"browser login failed: {proc.stderr.strip()[-400:]}")
    return json.loads(proc.stdout)
