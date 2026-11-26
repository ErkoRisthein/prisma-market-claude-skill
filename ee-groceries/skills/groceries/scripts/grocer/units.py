"""Number, energy, pack-size and quantity helpers shared by all store adapters."""
from __future__ import annotations

import math
import re

KJ_PER_KCAL = 4.184


def parse_number(value) -> float | None:
    """'9,10' -> 9.1, '<0,5 g' -> 0.5, None/'-' -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"\d+(?:[.,]\d+)?", str(value))
    return float(m.group().replace(",", ".")) if m else None


def parse_kcal(value) -> float | None:
    """Energy in kcal from strings like '393.3kJ/94kcal', '94 kcal', '418 kJ' or '55'."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*kcal", text, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*kj", text, re.I)
    if m:
        return round(float(m.group(1)) / KJ_PER_KCAL, 1)
    return parse_number(text)


_SIZE_RE = re.compile(r"(?:(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*(kg|g|gr|mg|l|ml|cl|dl|tk|tükki)\b", re.I)
_TO_BASE = {"kg": (1, "kg"), "g": (0.001, "kg"), "gr": (0.001, "kg"), "mg": (0.000001, "kg"),
            "l": (1, "l"), "ml": (0.001, "l"), "cl": (0.01, "l"), "dl": (0.1, "l"),
            "tk": (1, "tk"), "tükki": (1, "tk")}


def parse_pack_size(text: str | None) -> tuple[float | None, str | None]:
    """Net size of a pack in kg / l / tk from a product name or volume string. Last match wins."""
    if not text:
        return None, None
    matches = list(_SIZE_RE.finditer(text))
    if not matches:
        return None, None
    count, amount, unit = matches[-1].groups()
    factor, base = _TO_BASE[unit.lower()]
    size = float(amount.replace(",", ".")) * factor * (int(count) if count else 1)
    return round(size, 6), base


def snap_qty(qty: float, step: float = 1.0, minimum: float | None = None) -> tuple[float, bool]:
    """Round a quantity up to a valid multiple of `step`, at least `minimum`. 0 stays 0 (remove).

    Returns (quantity, adjusted).
    """
    if qty <= 0:
        return 0.0, False
    step = step if step and step > 0 else 1.0
    minimum = max(minimum or step, step)
    units = qty / step
    snapped = math.ceil(round(units, 6)) * step
    snapped = max(snapped, minimum)
    snapped = round(snapped, 3)
    return snapped, not math.isclose(snapped, qty, abs_tol=1e-9)
