"""Small, fast HTTP client over urllib: gzip, cookies, retries with backoff, bot-wall detection.

The transport is injectable so store adapters can be tested against recorded responses.
"""
from __future__ import annotations

import gzip
import http.cookiejar
import os
import sys
import json as jsonlib
import random
import re
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

DEFAULT_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
RETRY_STATUSES = {429, 502, 503, 504}
_CHALLENGE = re.compile(r"Just a moment\.\.\.|cf-chl|challenge-platform|Attention Required!|captcha-delivery", re.I)


class HttpError(Exception):
    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class BlockedError(HttpError):
    """The site answered with a bot-protection page instead of content."""


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes
    url: str = ""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self):
        try:
            return jsonlib.loads(self.body)
        except ValueError:
            raise HttpError(f"{_host(self.url)} answered HTTP {self.status}, not JSON: {self.text[:160]!r}",
                            self.status, self.text) from None


def _host(url: str) -> str:
    return urlsplit(url).netloc or url


def decode_body(raw: bytes, headers: dict) -> bytes:
    enc = {k.lower(): v for k, v in headers.items()}.get("content-encoding", "").lower()
    if enc == "gzip":
        return gzip.decompress(raw)
    if enc == "deflate":
        return zlib.decompress(raw)
    return raw


class UrllibTransport:
    """Default transport: urllib with a (optionally persistent) cookie jar."""

    def __init__(self, cookie_path: str | None = None):
        self.jar = http.cookiejar.MozillaCookieJar(cookie_path) if cookie_path else http.cookiejar.CookieJar()
        if cookie_path:
            try:
                self.jar.load(ignore_discard=True, ignore_expires=True)
            except (FileNotFoundError, http.cookiejar.LoadError):
                pass
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def __call__(self, method, url, headers, body, timeout):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as r:
                hdrs = dict(r.headers.items())
                return Response(r.status, hdrs, decode_body(r.read(), hdrs), r.geturl())
        except urllib.error.HTTPError as e:
            hdrs = dict(e.headers.items()) if e.headers else {}
            return Response(e.code, hdrs, decode_body(e.read() or b"", hdrs), url)

    def get_cookie(self, name: str, domain_part: str = "") -> str | None:
        for c in self.jar:
            if c.name == name and domain_part in c.domain:
                return c.value
        return None

    def set_cookie(self, name: str, value: str, domain: str, path: str = "/", expires: int | None = None,
                   secure: bool = True) -> None:
        self.jar.set_cookie(http.cookiejar.Cookie(
            0, name, value, None, False, domain, True, domain.startswith("."), path, True,
            secure, expires, expires is None, None, None, {}))

    def save(self) -> None:
        if isinstance(self.jar, http.cookiejar.MozillaCookieJar) and self.jar.filename:
            os.makedirs(os.path.dirname(self.jar.filename), mode=0o700, exist_ok=True)
            self.jar.save(ignore_discard=True, ignore_expires=True)
            os.chmod(self.jar.filename, 0o600)

    def clear(self) -> None:
        self.jar.clear()


@dataclass
class Http:
    transport: object = None
    headers: dict = field(default_factory=dict)
    retries: int = 2
    backoff: float = 0.6
    timeout: float = 20.0
    sleep: object = time.sleep

    def __post_init__(self):
        if self.transport is None:
            self.transport = UrllibTransport()

    # -- core ---------------------------------------------------------------

    def request(self, method: str, url: str, *, params=None, json=None, data=None, headers=None,
                safe: str = "", retries: int | None = None) -> Response:
        if params:
            query = urlencode({k: v for k, v in params.items() if v is not None}, safe=safe)
            url = f"{url}{'&' if '?' in url else '?'}{query}"
        hdrs = {"User-Agent": DEFAULT_UA, "Accept-Encoding": "gzip", "Accept-Language": "et,en;q=0.8"}
        hdrs.update(self.headers)
        body = None
        if json is not None:
            body = jsonlib.dumps(json, ensure_ascii=False).encode()
            hdrs["Content-Type"] = "application/json"
        elif data is not None:
            body = urlencode(data).encode() if isinstance(data, dict) else data
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        hdrs.update(headers or {})
        # Only reads are retried by default: a retried write (e.g. submitting an order) could happen twice.
        # Read-only POSTs (search APIs) opt in with an explicit `retries`.
        default = self.retries if method in ("GET", "HEAD") else 0
        attempts = (default if retries is None else retries) + 1
        last: HttpError | None = None
        for attempt in range(attempts):
            if attempt:
                self.sleep(self.backoff * 2 ** (attempt - 1) + random.random() * self.backoff / 2)
            try:
                resp = self.transport(method, url, hdrs, body, self.timeout)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last = HttpError(f"{_host(url)}: network error: {e}")
                continue
            resp.url = resp.url or url
            if os.environ.get("GROCER_DEBUG"):
                print(f"[http] {method} {url} {body[:300] if body else ''} -> {resp.status} {resp.text[:300]}", file=sys.stderr)
            if resp.status in RETRY_STATUSES:
                last = HttpError(f"{_host(url)} answered HTTP {resp.status}", resp.status, resp.text[:500])
                continue
            if _looks_blocked(resp):
                last = BlockedError(f"{_host(url)} returned a bot-protection page (HTTP {resp.status})", resp.status)
                continue
            return resp
        raise last  # type: ignore[misc]

    # -- helpers ------------------------------------------------------------

    def _checked(self, resp: Response, allow_error: bool) -> Response:
        if not resp.ok and not allow_error:
            raise HttpError(f"{_host(resp.url)} answered HTTP {resp.status}: {resp.text[:200]}", resp.status, resp.text)
        return resp

    def get_json(self, url, *, allow_error=False, **kw):
        return self._checked(self.request("GET", url, **kw), allow_error).json()

    def post_json(self, url, *, allow_error=False, **kw):
        return self._checked(self.request("POST", url, **kw), allow_error).json()

    def send_json(self, method, url, *, allow_error=False, **kw):
        return self._checked(self.request(method, url, **kw), allow_error).json()

    def get_text(self, url, *, allow_error=False, **kw) -> str:
        return self._checked(self.request("GET", url, **kw), allow_error).text

    def cookie(self, name: str, domain_part: str = "") -> str | None:
        getter = getattr(self.transport, "get_cookie", None)
        return getter(name, domain_part) if getter and domain_part else (getter(name) if getter else None)

    def save_cookies(self) -> None:
        saver = getattr(self.transport, "save", None)
        if saver:
            saver()


def _looks_blocked(resp: Response) -> bool:
    ctype = {k.lower(): v for k, v in resp.headers.items()}.get("content-type", "")
    if "json" in ctype or len(resp.body) > 400_000:
        return False
    head = resp.body[:20000].decode("utf-8", errors="ignore")
    return bool(_CHALLENGE.search(head))
