"""User profile from `.env` (address, contact, login method) and per-store machine state.

`.env` holds what the user edits; state files (cart ids, tokens, cookies) live in the state dir,
`$GROCER_STATE_DIR` or `~/.config/ee-groceries`, readable only by the user.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Old Prisma plugin keys still work as a fallback, so an existing .env keeps working.
LEGACY = {k: f"PRISMA_{k}" for k in (
    "FIRST_NAME", "LAST_NAME", "PHONE", "EMAIL", "DELIVERY_ADDRESS", "APARTMENT", "DRIVER_INFO",
    "PERSONAL_CODE", "AUTH_METHOD")}


def parse_env(text: str) -> dict:
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[key.strip()] = value
    return values


def env_file_path() -> str:
    explicit = os.environ.get("GROCER_ENV_FILE")
    if explicit:
        return explicit
    for candidate in (os.path.join(os.getcwd(), ".env"), os.path.join(SKILL_DIR, ".env")):
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(os.getcwd(), ".env")


@dataclass
class Profile:
    first_name: str | None
    last_name: str | None
    phone: str | None
    email: str | None
    address: str | None
    postcode: str | None
    city: str | None
    apartment: str | None
    driver_info: str | None


class Config:
    def __init__(self, file_values: dict | None = None, environ: dict | None = None):
        if file_values is None:
            path = env_file_path()
            file_values = parse_env(open(path, encoding="utf-8").read()) if os.path.isfile(path) else {}
        self.file_values = file_values
        self.environ = os.environ if environ is None else environ

    def get(self, key: str, default: str | None = None) -> str | None:
        for k in (key, LEGACY.get(key)):
            if not k:
                continue
            if self.environ.get(k):
                return self.environ[k]
            if self.file_values.get(k):
                return self.file_values[k]
        return default

    def require(self, key: str) -> str:
        value = self.get(key)
        if not value:
            raise KeyError(f"{key} is not set: add it to .env ({env_file_path()})")
        return value

    def profile(self) -> Profile:
        address = self.get("DELIVERY_ADDRESS")
        postcode = self.get("POSTCODE") or _postcode_from(address)
        return Profile(self.get("FIRST_NAME"), self.get("LAST_NAME"), self.get("PHONE"), self.get("EMAIL"),
                       address, postcode, self.get("CITY") or _city_from(address), self.get("APARTMENT"),
                       self.get("DRIVER_INFO"))


def _postcode_from(address: str | None) -> str | None:
    m = re.search(r"\b(\d{5})\b", address or "")
    return m.group(1) if m else None


def _city_from(address: str | None) -> str | None:
    m = re.search(r"\b\d{5}\s+([^\d,]+)$", (address or "").strip())
    return m.group(1).strip() if m else None


def state_dir() -> str:
    return os.environ.get("GROCER_STATE_DIR") or os.path.join(os.path.expanduser("~"), ".config", "ee-groceries")


class StateStore:
    """A small JSON file per store, mode 0600."""

    def __init__(self, directory: str, store: str):
        self.path = os.path.join(directory, f"{store}.json")
        self.cookie_path = os.path.join(directory, f"{store}.cookies.txt")

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.chmod(self.path, 0o600)

    def get(self, key: str, default=None):
        return self._read().get(key, default)

    def all(self) -> dict:
        return self._read()

    def update(self, **values) -> None:
        data = self._read()
        data.update(values)
        self._write(data)

    def delete(self, *keys: str) -> None:
        data = self._read()
        for k in keys:
            data.pop(k, None)
        self._write(data)
