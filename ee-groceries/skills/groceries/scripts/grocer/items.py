"""Item specs: the `ID:qty[:r]` strings used by every cart, validate and order command.

`r` allows the picker to substitute the item if it is out of stock.
"""
from __future__ import annotations

from dataclasses import dataclass


class ItemSpecError(ValueError):
    pass


@dataclass(frozen=True)
class ItemSpec:
    id: str
    qty: float
    replace: bool = False


def parse_item(text: str) -> ItemSpec:
    parts = text.strip().split(":")
    if not parts[0] or len(parts) > 3:
        raise ItemSpecError(f"Bad item '{text}': expected ID[:qty[:r]]")
    qty = 1.0
    if len(parts) >= 2:
        try:
            qty = float(parts[1].replace(",", "."))
        except ValueError:
            raise ItemSpecError(f"Bad quantity in '{text}'") from None
        if qty < 0:
            raise ItemSpecError(f"Negative quantity in '{text}'")
    replace = False
    if len(parts) == 3:
        if parts[2].lower() != "r":
            raise ItemSpecError(f"Bad flag in '{text}': only 'r' (allow substitution) is supported")
        replace = True
    return ItemSpec(parts[0], qty, replace)


def parse_items(texts) -> list[ItemSpec]:
    """Parse and merge duplicates (quantities add up; substitution allowed if any line allows it)."""
    merged: dict[str, ItemSpec] = {}
    for text in texts:
        item = parse_item(text)
        prev = merged.get(item.id)
        merged[item.id] = item if prev is None else ItemSpec(item.id, round(prev.qty + item.qty, 3), prev.replace or item.replace)
    return list(merged.values())


def _fmt_qty(q: float) -> str:
    return str(int(q)) if float(q).is_integer() else f"{q:g}"


def format_items(items) -> str:
    return " ".join(f"{i.id}:{_fmt_qty(i.qty)}{':r' if i.replace else ''}" for i in items)
