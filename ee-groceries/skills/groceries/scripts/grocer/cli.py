"""`groceries`: one command line over every supported store. Prints JSON on stdout.

Exit codes: 0 ok, 1 the store failed, 2 bad input or unsupported in that store, 3 login needed.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from . import __version__
from .compare import compare
from .http import HttpError
from .items import ItemSpecError, parse_items
from .models import Record
from .stores import STORES, store_class
from .stores.base import AuthRequired, NotSupported, StoreError

BRIEF_FIELDS = ("id", "name", "price", "regular_price", "discount_pct", "loyalty_price", "unit_price", "unit",
                "pack_size", "sold_by_weight", "qty_step", "in_stock", "ean", "brand")


class UsageError(Exception):
    pass


def default_store_factory(store_id: str):
    from .config import Config, StateStore, state_dir
    from .http import Http, UrllibTransport
    cls = store_class(store_id)
    state = StateStore(state_dir(), store_id)
    http = Http(transport=UrllibTransport(state.cookie_path), headers=dict(getattr(cls, "http_headers", {})))
    return cls(http=http, state=state, config=Config())


def to_jsonable(value):
    if isinstance(value, Record):
        return value.to_dict()
    if isinstance(value, list):
        return [to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    return value


def brief_product(p) -> dict:
    d = p.to_dict()
    out = {k: d[k] for k in BRIEF_FIELDS if k in d}
    if out.get("sold_by_weight") is False:
        out.pop("sold_by_weight")
        out.pop("qty_step", None)
    if out.get("in_stock") is True:
        out.pop("in_stock")
    return out


def search_result(res, full: bool) -> dict:
    d = {"store": res.store, "query": res.query, "total": res.total}
    if res.offset:
        d["offset"] = res.offset
    d["products"] = [p.to_dict() if full else brief_product(p) for p in res.products]
    return d


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="groceries", description="Estonian online grocery shopping (Selver, Barbora, Rimi).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("stores", help="list stores and what each supports")

    c = sub.add_parser("selftest", help="live read-only check of each store's search, product and category parsing")
    c.add_argument("-s", "--stores", default="all")

    s = sub.add_parser("search", help="search products (one or more stores, in parallel)")
    s.add_argument("query")
    s.add_argument("-s", "--stores", default="selver", help="comma-separated store ids, or 'all' (default selver)")
    s.add_argument("-n", "--limit", type=int, default=10)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("--sort", choices=["relevance", "price", "price-desc", "unit-price"], default="relevance")
    s.add_argument("--full", action="store_true", help="include images, nutrition, ingredients where available")

    for name, help_ in (("product", "full product details incl. nutrition, ingredients, allergens"),
                        ("image", "download product images; prints local file paths")):
        c = sub.add_parser(name, help=help_)
        c.add_argument("store")
        c.add_argument("ids", nargs="+")

    c = sub.add_parser("categories", help="list categories (top level, children of PARENT, or --tree)")
    c.add_argument("store")
    c.add_argument("parent", nargs="?")
    c.add_argument("--tree", action="store_true")

    c = sub.add_parser("category", help="list products in a category")
    c.add_argument("store")
    c.add_argument("slug")
    c.add_argument("-n", "--limit", type=int, default=50)
    c.add_argument("--offset", type=int, default=0)
    c.add_argument("--full", action="store_true")

    c = sub.add_parser("locations", help="pickup points / delivery methods")
    c.add_argument("store")

    c = sub.add_parser("validate", help="availability, prices and estimated total for ID:qty[:r] items")
    c.add_argument("store")
    c.add_argument("items", nargs="+")

    c = sub.add_parser("compare", help="price a shopping list (query[:qty]) across stores")
    c.add_argument("items", nargs="+")
    c.add_argument("-s", "--stores", default="all")
    c.add_argument("-n", "--candidates", type=int, default=3)

    c = sub.add_parser("cart", help="view or change the store cart: view|set|add|remove|replace|clear|share")
    c.add_argument("store")
    c.add_argument("action", nargs="?", default="view", choices=["view", "set", "add", "remove", "replace", "clear", "share"])
    c.add_argument("items", nargs="*")

    c = sub.add_parser("auth", help="login: status|login|import JSON|set KEY=VALUE...|logout")
    c.add_argument("store")
    c.add_argument("action", nargs="?", default="status", choices=["status", "login", "import", "set", "logout"])
    c.add_argument("values", nargs="*")
    c.add_argument("--print-code", action="store_true", help="login: print Playwright code for an external browser instead")

    c = sub.add_parser("slots", help="delivery slots (optionally for one YYYY-MM-DD date)")
    c.add_argument("store")
    c.add_argument("date", nargs="?")

    c = sub.add_parser("reserve", help="reserve a delivery slot")
    c.add_argument("store")
    c.add_argument("slot_id")

    c = sub.add_parser("order", help="place an order for ID:qty[:r] items in the reserved slot")
    c.add_argument("store")
    c.add_argument("items", nargs="+")
    c.add_argument("--slot", help="slot id (default: the last reserved slot)")
    c.add_argument("--payment", help="payment method (store specific; see `cards`)")
    c.add_argument("--dry-run", action="store_true", help="prepare everything but do not submit")

    c = sub.add_parser("cards", help="saved payment cards / payment methods")
    c.add_argument("store")

    c = sub.add_parser("pay", help="pay for a placed order")
    c.add_argument("store")
    c.add_argument("order_id")
    c.add_argument("--card")

    c = sub.add_parser("orders", help="order history: list|detail ID|items ID")
    c.add_argument("store")
    c.add_argument("action", nargs="?", default="list", choices=["list", "detail", "items"])
    c.add_argument("order_id", nargs="?")
    c.add_argument("-n", "--limit", type=int, default=10)

    c = sub.add_parser("edit-order", help="change a placed order: show|set|add|remove|replace|slot")
    c.add_argument("store")
    c.add_argument("order_id")
    c.add_argument("action", choices=["show", "set", "add", "remove", "replace", "slot"])
    c.add_argument("args", nargs="*")

    c = sub.add_parser("favorites", help="favorites: list|add ID|remove ID")
    c.add_argument("store")
    c.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove"])
    c.add_argument("product_id", nargs="?")
    return p


def _store_ids(spec: str, known: list[str]) -> list[str]:
    ids = known if spec == "all" else [s.strip() for s in spec.split(",") if s.strip()]
    for sid in ids:
        if sid not in known:
            raise UsageError(f"Unknown store '{sid}'. Known: {', '.join(known)}")
    return ids


def _parallel(fn, keys):
    def safe(key):
        try:
            return fn(key)
        except (StoreError, Exception) as e:
            return {"store": key, "error": str(e)}
    with ThreadPoolExecutor(max_workers=max(1, len(keys))) as pool:
        return list(pool.map(safe, keys))


def selftest(get_store, ids: list[str]) -> dict:
    """Quick live probe per store: catches a store changing its API or markup before a real shop does."""
    import time

    def check(sid):
        store, checks, started = get_store(sid), {}, time.monotonic()
        try:
            res = store.search("piim", limit=5)
            named = [p for p in res.products if p.name and p.price]
            checks["search"] = f"{len(named)}/{len(res.products)} products with name and price"
            if not named:
                raise StoreError("search returned no usable products")
            if "product" in store.capabilities():
                p = store.product(named[0].id)
                checks["product"] = f"{p.name}: price {p.price}, nutrition {'yes' if p.nutrition else 'no'}"
            if "categories" in store.capabilities():
                checks["categories"] = f"{len(store.categories())} top-level"
            return sid, {"ok": True, "seconds": round(time.monotonic() - started, 2), "checks": checks}
        except Exception as e:  # report and keep checking the other stores
            return sid, {"ok": False, "error": str(e), "checks": checks}

    with ThreadPoolExecutor(max_workers=max(1, len(ids))) as pool:
        return dict(pool.map(check, ids))


def dispatch(args, get_store, known: list[str]):
    cmd = args.command
    if cmd == "stores":
        out = []
        for sid in known:
            try:
                cls = type(get_store(sid))
                out.append({"id": sid, "name": cls.name or sid, "capabilities": cls.capabilities(),
                            "notes": list(getattr(cls, "notes", []))})
            except (ImportError, AttributeError) as e:
                out.append({"id": sid, "error": f"not available: {e}"})
        return out

    if cmd == "selftest":
        return selftest(get_store, _store_ids(args.stores, known))

    if cmd == "search":
        ids = _store_ids(args.stores, known)
        run = lambda sid: search_result(get_store(sid).search(args.query, args.limit, args.offset, args.sort), args.full)
        return run(ids[0]) if len(ids) == 1 else _parallel(run, ids)

    if cmd == "compare":
        ids = _store_ids(args.stores, known)
        return compare({sid: get_store(sid) for sid in ids}, parse_items(args.items), args.candidates)

    if args.store not in known:
        raise UsageError(f"Unknown store '{args.store}'. Known: {', '.join(known)}")
    store = get_store(args.store)

    if cmd == "product":
        return store.products(args.ids)
    if cmd == "image":
        from .images import download_images
        return download_images(store, args.ids)
    if cmd == "categories":
        return store.category_tree() if args.tree else store.categories(args.parent)
    if cmd == "category":
        return search_result(store.category(args.slug, args.limit, args.offset), args.full)
    if cmd == "locations":
        return store.locations()
    if cmd == "validate":
        return store.validate(parse_items(args.items))
    if cmd == "cart":
        items = parse_items(args.items) if args.action in ("set", "add", "replace") else []
        return {
            "view": store.cart, "set": lambda: store.cart_set(items), "add": lambda: store.cart_add(items),
            "remove": lambda: store.cart_remove(args.items), "replace": lambda: store.cart_replace(items),
            "clear": store.cart_clear, "share": lambda: {"url": store.cart_share()},
        }[args.action]()
    if cmd == "auth":
        if args.action == "import":
            text = " ".join(args.values) if args.values else sys.stdin.read()
            try:
                return store.auth_import(json.loads(text))
            except ValueError as e:
                raise UsageError(f"auth import: {e}") from None
        values = dict(v.split("=", 1) for v in args.values if "=" in v)
        return {"status": store.auth_status, "login": lambda: store.login(print_code=args.print_code),
                "set": lambda: store.auth_set(values), "logout": store.logout}[args.action]()
    if cmd == "slots":
        return store.slots(args.date)
    if cmd == "reserve":
        return store.reserve(args.slot_id)
    if cmd == "order":
        return store.place_order(parse_items(args.items), slot_id=args.slot, payment=args.payment, dry_run=args.dry_run)
    if cmd == "cards":
        return store.cards()
    if cmd == "pay":
        return store.pay(args.order_id, args.card)
    if cmd == "orders":
        if args.action == "list":
            return store.orders(args.limit)
        if not args.order_id:
            raise UsageError("orders detail/items needs an order id")
        order = store.order(args.order_id)
        if args.action == "items":
            return " ".join(f"{l.id}:{l.qty:g}{':r' if l.replace else ''}" for l in order.lines)
        return order
    if cmd == "edit-order":
        if args.action == "show":
            return store.order(args.order_id)
        if args.action == "slot":
            if not args.args:
                raise UsageError("edit-order slot needs a slot id")
            return store.edit_order(args.order_id, [], mode="slot", slot_id=args.args[0])
        items = [i for i in args.args] if args.action == "remove" else args.args
        specs = parse_items([f"{i}:0" for i in items] if args.action == "remove" else items)
        return store.edit_order(args.order_id, specs, mode="set" if args.action == "remove" else args.action)
    if cmd == "favorites":
        if args.action == "list":
            return store.favorites()
        if not args.product_id:
            raise UsageError(f"favorites {args.action} needs a product id")
        return (store.favorite_add if args.action == "add" else store.favorite_remove)(args.product_id)
    raise UsageError(f"Unknown command {cmd}")


def main(argv=None, store_factory=None, store_ids=None) -> int:
    known = list(store_ids or STORES)
    factory = store_factory or default_store_factory
    cache = {}

    def get_store(sid):
        if sid not in cache:
            cache[sid] = factory(sid)
        return cache[sid]

    try:
        args = build_parser().parse_args(argv)
        result = dispatch(args, get_store, known)
    except (UsageError, ItemSpecError, NotSupported, KeyError) as e:
        print(f"error: {e.args[0] if e.args else e}", file=sys.stderr)
        return 2
    except AuthRequired as e:
        print(f"error: {e}", file=sys.stderr)
        return 3
    except (StoreError, HttpError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if isinstance(result, str):
        print(result)
    else:
        print(json.dumps(to_jsonable(result), ensure_ascii=False, indent=1))
    if args.command == "selftest" and not all(r.get("ok") for r in result.values()):
        return 1
    return 0
