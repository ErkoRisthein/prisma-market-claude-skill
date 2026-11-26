"""Store registry. Adding a shop: write `stores/<id>.py` with a `Store` subclass and list it here."""
from __future__ import annotations

import importlib

STORES = {
    "selver": "grocer.stores.selver:SelverStore",
    "barbora": "grocer.stores.barbora:BarboraStore",
    "rimi": "grocer.stores.rimi:RimiStore",
}


def store_class(store_id: str):
    try:
        module_name, cls_name = STORES[store_id].split(":")
    except KeyError:
        raise KeyError(f"Unknown store '{store_id}'. Known: {', '.join(STORES)}") from None
    return getattr(importlib.import_module(module_name), cls_name)


def available() -> list[str]:
    out = []
    for sid in STORES:
        try:
            store_class(sid)
            out.append(sid)
        except (ImportError, AttributeError):
            pass
    return out
