"""Test doubles: a scripted HTTP transport that serves fixtures and records requests."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from grocer.http import Response
from tests import FIXTURES


def fixture_bytes(path: str) -> bytes:
    with open(os.path.join(FIXTURES, path), "rb") as f:
        return f.read()


def fixture_json(path: str):
    return json.loads(fixture_bytes(path))


@dataclass
class Sent:
    method: str
    url: str
    headers: dict
    body: bytes | None

    @property
    def path(self) -> str:
        return urlsplit(self.url).path

    @property
    def query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlsplit(self.url).query, keep_blank_values=True).items()}

    def json(self):
        return json.loads(self.body) if self.body else None


@dataclass
class Route:
    method: str
    pattern: re.Pattern
    responses: list
    body_match: str | None = None


@dataclass
class FakeTransport:
    """Routes (method, url regex[, body substring]) to canned responses, in order of registration.

    A route with several responses serves them in turn and then repeats the last one.
    """
    routes: list = field(default_factory=list)
    sent: list = field(default_factory=list)
    cookies: dict = field(default_factory=dict)

    def on(self, method: str, url_regex: str, *responses, body: str | None = None,
           fixture: str | None = None, status: int = 200) -> "FakeTransport":
        if fixture is not None:
            responses = (*responses, respond(fixture=fixture, status=status))
        resps = [r if isinstance(r, Response) else respond(r) for r in responses]
        self.routes.append(Route(method.upper(), re.compile(url_regex), resps, body))
        return self

    def first(self, method: str, url_regex: str, *responses, body: str | None = None,
              fixture: str | None = None, status: int = 200) -> "FakeTransport":
        """Register a route that takes precedence over earlier ones."""
        self.on(method, url_regex, *responses, body=body, fixture=fixture, status=status)
        self.routes.insert(0, self.routes.pop())
        return self

    def __call__(self, method, url, headers, body, timeout):
        self.sent.append(Sent(method, url, dict(headers), body))
        for route in self.routes:
            if route.method != method or not route.pattern.search(url):
                continue
            if route.body_match and (body is None or route.body_match.encode() not in body):
                continue
            return route.responses.pop(0) if len(route.responses) > 1 else route.responses[0]
        raise AssertionError(f"No fake route for {method} {url}")

    def get_cookie(self, name):
        return self.cookies.get(name)

    def requests_to(self, path_part: str) -> list:
        return [s for s in self.sent if path_part in s.url]


def respond(payload=None, status: int = 200, fixture: str | None = None, headers: dict | None = None) -> Response:
    if fixture is not None:
        body = fixture_bytes(fixture)
        if fixture.endswith(".json"):
            data = json.loads(body)
            if isinstance(data, dict) and "_fixture_note" in data and "response" in data:
                body = json.dumps(data["response"]).encode()   # annotated capture: serve the real response
    elif isinstance(payload, (bytes, bytearray)):
        body = bytes(payload)
    elif isinstance(payload, str):
        body = payload.encode()
    else:
        body = json.dumps(payload).encode()
    return Response(status=status, headers=headers or {}, body=body, url="")
