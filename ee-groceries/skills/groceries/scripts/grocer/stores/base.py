"""The store interface. A new shop is one subclass that overrides what the shop supports.

Every method returns the store-neutral records from `grocer.models`, so the CLI, the
cross-store comparison and the skill never need to know which shop they are talking to.
"""
from __future__ import annotations

import os

from ..auth import BrowserLogin, import_session, login_step, run_visible_login
from ..config import Config, StateStore, state_dir
from ..http import Http
from ..items import ItemSpec, format_items
from ..models import Cart, Product
from ..units import snap_qty


class StoreError(Exception):
    """The shop refused or failed a request; the message is meant for the user."""


class NotSupported(StoreError):
    pass


class AuthRequired(StoreError):
    pass


# Capability name -> method that implements it. A store has a capability when it overrides the method.
CAPABILITIES = {
    "search": "search", "product": "products", "categories": "categories", "category": "category",
    "locations": "locations", "cart": "cart_set", "share": "cart_share", "login": "login",
    "slots": "slots", "reserve": "reserve", "order": "place_order", "pay": "pay", "cards": "cards",
    "orders": "orders", "edit-order": "edit_order", "favorites": "favorites",
}
# Capabilities a store gets from class attributes rather than overridden methods.
ATTRIBUTE_CAPABILITIES = {"login": "browser_login"}


class Store:
    id = ""
    name = ""
    home_url = ""
    #: Fees and rules to mention when presenting a basket.
    notes: list[str] = []
    #: How to log in in a browser (None: the store has no login support).
    browser_login: BrowserLogin | None = None
    #: localStorage key -> state key, for what the browser login reads.
    session_storage: dict = {}

    def __init__(self, http: Http, state: StateStore, config: Config):
        self.http = http
        self.state = state
        self.config = config

    @classmethod
    def capabilities(cls) -> list[str]:
        caps = []
        for cap, meth in CAPABILITIES.items():
            attr = ATTRIBUTE_CAPABILITIES.get(cap)
            if getattr(cls, meth) is not getattr(Store, meth) or (attr and getattr(cls, attr) is not None):
                caps.append(cap)
        return caps

    def _unsupported(self, what: str):
        raise NotSupported(f"{self.name} does not support {what} (yet)")

    # -- catalogue ------------------------------------------------------------

    def search(self, query: str, limit: int = 10, offset: int = 0, sort: str = "relevance"):
        self._unsupported("search")

    def products(self, ids: list[str]) -> list[Product]:
        self._unsupported("product lookup")

    def product(self, product_id: str) -> Product:
        found = self.products([product_id])
        if not found:
            raise StoreError(f"{self.name}: product {product_id} not found")
        return found[0]

    def images(self, product_id: str) -> list[str]:
        p = self.product(product_id)
        return [p.image] if p.image else []

    def categories(self, parent: str | None = None):
        self._unsupported("categories")

    def category_tree(self, depth: int = 3):
        """Nested categories. Stores that can fetch the whole tree in one request override this."""
        def walk(parent, level):
            nodes = self.categories(parent)
            if level < depth:
                for node in nodes:
                    node.children = walk(node.slug or node.id, level + 1)
            return nodes
        return walk(None, 1)

    def category(self, slug: str, limit: int = 50, offset: int = 0):
        self._unsupported("category listing")

    def locations(self):
        self._unsupported("pickup locations")

    # -- validation -------------------------------------------------------------

    def validate(self, items: list[ItemSpec]) -> dict:
        """Availability, current prices and an estimated total, without touching any cart."""
        found = self.products([i.id for i in items])
        by_key = {}
        for p in found:
            by_key[p.id] = p
            if p.ean:
                by_key[p.ean] = p
        lines, warnings, total = [], [], 0.0
        for item in items:
            p = by_key.get(item.id)
            if p is None:
                lines.append({"id": item.id, "status": "not found"})
                warnings.append(f"{item.id}: not found at {self.name}")
                continue
            qty, adjusted = snap_qty(item.qty, p.qty_step or 1, p.min_qty)
            line_total = round((p.price or 0) * qty, 2)
            status = "ok" if p.in_stock is not False else "out of stock"
            if p.in_stock is not False:
                total += line_total
            else:
                warnings.append(f"{p.id} {p.name}: out of stock" + ("" if item.replace else " (no substitution allowed)"))
            if adjusted:
                warnings.append(f"{p.id} {p.name}: quantity {item.qty:g} -> {qty:g} (sold in steps of {p.qty_step:g})")
            lines.append({"id": p.id, "name": p.name, "qty": qty, "price": p.price, "loyalty_price": p.loyalty_price,
                          "total": line_total, "status": status, "replace": item.replace})
        resolved = [ItemSpec(l["id"], l["qty"], l["replace"]) for l in lines if l.get("status") == "ok"]
        return {"store": self.id, "lines": lines, "estimated_total": round(total, 2), "warnings": warnings,
                "items": format_items(resolved), "notes": self.notes}

    # -- cart -------------------------------------------------------------------

    def cart(self) -> Cart:
        self._unsupported("a cart")

    def cart_set(self, items: list[ItemSpec]) -> Cart:
        """Set exact quantities (0 removes) and substitution flags for the given lines."""
        self._unsupported("a cart")

    def canonical_ids(self, ids: list[str]) -> dict:
        """Map ids as the user typed them to the ids the store's cart uses (e.g. short -> 18-digit, EAN -> SKU)."""
        return {i: i for i in ids}

    def _canonical(self, items: list[ItemSpec]) -> list[ItemSpec]:
        mapping = self.canonical_ids([i.id for i in items])
        return [ItemSpec(mapping.get(i.id, i.id), i.qty, i.replace) for i in items]

    def cart_add(self, items: list[ItemSpec]) -> Cart:
        """Increase quantities. A line keeps its substitution permission unless `:r` grants it now."""
        current = {l.id: l for l in self.cart().lines}
        out = []
        for i in self._canonical(items):
            line = current.get(i.id)
            out.append(ItemSpec(i.id, round((line.qty if line else 0) + i.qty, 3), i.replace or bool(line and line.replace)))
        return self.cart_set(out)

    def cart_remove(self, ids: list[str]) -> Cart:
        return self.cart_set(self._canonical([ItemSpec(i, 0) for i in ids]))

    def cart_replace(self, items: list[ItemSpec]) -> Cart:
        """Make the cart contain exactly these items."""
        items = self._canonical(items)
        wanted = {i.id for i in items}
        # Promo gifts are added by the shop and are not ours to remove.
        stale = [ItemSpec(l.id, 0) for l in self.cart().lines if l.id not in wanted and l.note != "gift"]
        return self.cart_set(stale + list(items))

    def cart_clear(self) -> Cart:
        return self.cart_set([ItemSpec(l.id, 0) for l in self.cart().lines])

    def cart_share(self) -> str:
        self._unsupported("cart share links")

    # -- account ----------------------------------------------------------------

    def auth_status(self) -> dict:
        """Whether the saved session still works. Stores override with a real check."""
        if self.browser_login is None:
            return {"store": self.id, "logged_in": False, "note": f"{self.name} has no login support yet"}
        return {"store": self.id, "logged_in": bool(self.state.get("token") or self.http.cookie("__session__"))}

    #: (login, profile_dir) -> session dict; swapped in tests.
    browser_runner = staticmethod(run_visible_login)

    def login(self, print_code: bool = False):
        """Open a visible Chrome window, let the user log in, save the session.

        `print_code` returns Playwright code for an external browser instead (the MCP fallback)."""
        if self.browser_login is None:
            self._unsupported("login")
        if print_code:
            return login_step(self.id, self.name, self.browser_login)
        profile = os.path.join(os.path.dirname(self.state.path) or state_dir(), "browser-profile")
        try:
            result = self.browser_runner(self.browser_login, profile)
        except (RuntimeError, OSError) as e:
            raise StoreError(f"{self.name}: {e}") from None
        if result.get("status") != "logged_in":
            raise StoreError(f"{self.name}: login not completed in time ({result.get('status')}); run it again")
        return self.auth_import(result)

    def auth_import(self, result) -> dict:
        """Save the session returned by the `login` browser code, keeping what was in the guest cart."""
        if self.browser_login is None:
            self._unsupported("login")
        pending = self._guest_lines()
        out = import_session(self.state, self.http.transport, result, self.session_storage)
        self.after_login()
        if pending:
            self.cart_set(pending)
            out["restored_cart_lines"] = len(pending)
        return {**out, **self.auth_status()}

    def _guest_lines(self) -> list[ItemSpec]:
        """Cart lines to carry over a login (store gifts excluded). Best effort: no cart, no lines."""
        try:
            return [ItemSpec(l.id, l.qty, bool(l.replace)) for l in self.cart().lines if l.note != "gift" and l.qty]
        except (StoreError, NotImplementedError, OSError, ValueError):
            return []

    def after_login(self) -> None:
        """Hook: e.g. switch from a guest cart to the customer's cart."""

    def auth_set(self, values: dict) -> dict:
        allowed = set(self.session_storage.values())
        unknown = set(values) - allowed
        if unknown:
            raise StoreError(f"{self.name}: can set {', '.join(sorted(allowed)) or 'nothing'}, not {', '.join(sorted(unknown))}")
        self.state.update(**values)
        return self.auth_status()

    def logout(self) -> dict:
        self.state.delete("token", "refresh_token", "user", "cart")
        clear = getattr(self.http.transport, "clear", None)
        if clear:
            clear()
            self.http.save_cookies()
        return {"store": self.id, "logged_in": False}

    def require_login(self) -> None:
        if not self.auth_status().get("logged_in"):
            raise AuthRequired(f"{self.name}: not logged in. Run `groceries auth {self.id} login` first.")

    # -- checkout ---------------------------------------------------------------

    def slots(self, date: str | None = None):
        self._unsupported("delivery slots")

    def reserve(self, slot_id: str):
        self._unsupported("slot reservation")

    def place_order(self, items: list[ItemSpec], slot_id: str | None = None, **options):
        self._unsupported("ordering")

    def cards(self):
        self._unsupported("saved cards")

    def pay(self, order_id: str, card_id: str | None = None):
        self._unsupported("payment")

    # -- after the order --------------------------------------------------------

    def orders(self, limit: int = 10):
        self._unsupported("order history")

    def order(self, order_id: str):
        self._unsupported("order details")

    def edit_order(self, order_id: str, items: list[ItemSpec], mode: str = "set"):
        self._unsupported("editing orders")

    def favorites(self):
        self._unsupported("favorites")

    def favorite_add(self, product_id: str):
        self._unsupported("favorites")

    def favorite_remove(self, product_id: str):
        self._unsupported("favorites")
