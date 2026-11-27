"""Barbora (barbora.ee, Maxima): a JSON API behind barbora.ee/proxy, cookie session.

Catalogue calls work anonymously. Without login the cart is kept in the state file and priced by
Barbora's stateless guest-cart endpoint (fees, minimum order, substitution flags included); after
login the server cart, slots, favorites and orders are used. See docs/api/barbora.md.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

from ..auth import BrowserLogin
from ..http import HttpError
from ..items import ItemSpec, format_items
from ..models import BrowserStep, Card, Cart, CartLine, Category, Nutrition, Order, OrderLine, Product, Reservation, SearchResult, Slot
from ..text import strip_tags
from ..units import snap_qty
from .base import AuthRequired, Store, StoreError

BASE = "https://barbora.ee"
API = f"{BASE}/proxy/api"
ORDERING = {"price": "priceAsc", "price-desc": "priceDesc", "unit-price": "comparativePriceAsc"}
MAX_LIMIT = 200
PACKAGING_FEE_ID = "000000000000009170"
CATEGORY_TTL = 24 * 3600


def full_id(product_id: str) -> str:
    """Barbora ids are 18-digit, zero-padded SAP material numbers; accept the short form too."""
    return product_id.zfill(18) if product_id.isdigit() else product_id


def _image(raw: dict) -> str | None:
    originals = raw.get("imagesOriginal") or []
    if originals:
        base, dot, ext = originals[0].rpartition(".")
        return f"{base}_m.{ext}" if dot else originals[0]
    return (raw.get("images") or [None])[0] or raw.get("image")


def to_product(raw: dict) -> Product:
    promo = raw.get("promotion") or {}
    price = raw.get("price")
    loyalty = None
    regular = promo.get("oldPrice")
    if promo.get("loyaltyCardRequired") and regular:
        # Barbora shows the AITÄH card price as `price`; the shelf price is `oldPrice`.
        loyalty, price, regular = price, regular, None
    comparative = raw.get("comparativeUnit") or {}
    unit_rules = raw.get("unit") or {}
    by_weight = unit_rules.get("type") == "kg"
    nutrients = raw.get("nutrients") or {}
    value = lambda k: (nutrients.get(k) or {}).get("value")
    nutrition = Nutrition(kcal=value("calories"), protein=value("protein"), carbs=value("carbohydrates"),
                          sugar=value("sugar"), fat=value("fat"), saturated_fat=value("saturatedFat"), salt=value("salt"))
    net = raw.get("netAmount")
    unit = (comparative.get("type") or "").lower() or None
    pack = None
    if net and not by_weight:
        pack = f"{net:g} {'ml' if unit == 'l' else 'g'}" if unit in ("kg", "l") else f"{net:g}"
    return Product(
        store="barbora", id=raw["id"], name=raw.get("title") or "", price=price, regular_price=regular,
        discount_pct=promo.get("percentage") if regular else None, loyalty_price=loyalty,
        unit_price=comparative.get("price"), unit=unit, pack_size=pack, sold_by_weight=by_weight,
        qty_step=unit_rules.get("step") or 1.0, min_qty=unit_rules.get("min") or None,
        in_stock=raw.get("status") == "active" if raw.get("status") else None, brand=raw.get("brand"),
        category=(raw.get("categoryPathUrl") or "").split("/")[-1].replace("-", " ") or None,
        origin=raw.get("countryOfOrigin"), url=f"{BASE}/p/{raw['url']}" if raw.get("url") else None, image=_image(raw),
        nutrition=None if nutrition.is_empty() else nutrition, ingredients=strip_tags(raw.get("ingredients")),
        allergens=strip_tags(raw.get("allergens")), age_restricted=bool(raw.get("ageLimitation") or raw.get("isAlcohol")) or None)


def _hour_bounds(day: str, hour: dict) -> tuple[str, str]:
    start, _, end = (hour.get("hour") or "").partition(" - ")
    if start and end:
        return f"{day}T{start.strip()}", f"{day}T{end.strip()}"
    t = (hour.get("deliveryTime") or f"{day}T00:00")[:16]
    return t, t


class BarboraStore(Store):
    id = "barbora"
    name = "Barbora"
    home_url = BASE
    notes = ["Minimum order 19.99 EUR", "Delivery 2.99 EUR, free from 69.99 EUR", "Packaging fee 1.69-4.99 EUR by basket size",
             "Small-cart fee 1.49 EUR under 34.99 EUR", "Many promo prices need the AITÄH loyalty card"]
    http_headers = {"Accept": "application/json", "Origin": BASE, "Referer": f"{BASE}/"}
    browser_login = BrowserLogin(
        url=f"{BASE}/login",
        logged_in_js="fetch('/proxy/api/v1/user/info', { credentials: 'include' }).then((r) => r.ok)",
        cookie_urls=[BASE],
        hint="log in with e-mail and password (1Password can fill it), tick 'Jäta mind meelde'",
        stay_on_hosts=["barbora.ee"])

    _tree_cache = None

    # -- helpers ----------------------------------------------------------------

    def _get(self, path: str, **params):
        return self.http.get_json(f"{API}{path}", params=params or None)

    def _send(self, method: str, path: str, body=None):
        resp = self.http.request(method, f"{API}{path}", json=body)   # reads retry, writes never do
        if resp.status == 401:
            raise AuthRequired("Barbora: not logged in (or the session expired). Run `groceries auth barbora login`.")
        if not resp.ok:
            try:
                err = resp.json()
                message = err.get("detail") or err.get("code") or err.get("message") or resp.text[:200]
            except HttpError:
                message = resp.text[:200]
            raise StoreError(f"Barbora: {message}")
        return resp.json() if resp.body.strip() else {}

    def _user(self) -> dict | None:
        resp = self.http.request("GET", f"{API}/v1/user/info", retries=1)
        return resp.json() if resp.ok else None

    def _logged_in(self) -> bool:
        if getattr(self, "_login_known", None) is None:
            self._login_known = self._user() is not None
        return self._login_known

    def require_login(self):
        if not self._logged_in():
            raise AuthRequired("Barbora: not logged in. Run `groceries auth barbora login` first.")

    def auth_status(self):
        user = self._user()
        if not user:
            return {"store": self.id, "logged_in": False}
        name = f"{user.get('name') or ''} {user.get('surname') or ''}".strip()
        return {"store": self.id, "logged_in": True, "name": name or None,
                "substitutes_default": user.get("substitutesAllowed")}

    def after_login(self):
        # The locally kept guest cart is carried over by Store.auth_import into the account cart.
        self._login_known = None
        self.state.update(guest_items=[])

    # -- catalogue --------------------------------------------------------------

    def _listing(self, path: str, query: str, limit: int, offset: int, sort: str, **params) -> SearchResult:
        params.update({"Offset": offset, "Limit": max(1, min(limit, MAX_LIMIT))})
        if sort in ORDERING:
            params["Ordering"] = ORDERING[sort]
        data = self._get(path, **params)
        return SearchResult(store=self.id, query=query, total=data.get("count"), offset=offset,
                            products=[to_product(i) for i in data.get("inventories") or []])

    def search(self, query, limit=10, offset=0, sort="relevance"):
        return self._listing("/v1/search/constructor/search", query, limit, offset, sort, SearchText=query)

    def _product(self, product_id: str) -> Product | None:
        resp = self.http.request("GET", f"{API}/v1/product/{full_id(product_id)}", retries=1)
        return to_product(resp.json()) if resp.ok else None

    def products(self, ids):
        with ThreadPoolExecutor(max_workers=min(4, len(ids) or 1)) as pool:
            return [p for p in pool.map(self._product, ids) if p is not None]

    def _tree(self) -> list:
        if BarboraStore._tree_cache is not None and self._tree_cache_path() == BarboraStore._tree_cache[0]:
            return BarboraStore._tree_cache[1]
        path = self._tree_cache_path()
        tree = None
        if path and os.path.exists(path) and time.time() - os.path.getmtime(path) < CATEGORY_TTL:
            with open(path, encoding="utf-8") as f:
                tree = json.load(f)
        if tree is None:
            tree = self._get("/v1/categories/tree")
            if path:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(tree, f, ensure_ascii=False)
        BarboraStore._tree_cache = (path, tree)
        return tree

    def _tree_cache_path(self) -> str | None:
        return self.state.path.replace(".json", ".categories.json") if self.state else None

    @staticmethod
    def _short_id(ref: str) -> str:
        parts = ref.strip("/").split("/")
        return parts[1] if parts[0] == "c" and len(parts) > 1 else parts[0]

    def _to_category(self, node: dict) -> Category:
        return Category(store=self.id, id=node["shortId"], name=node["name"], slug=node.get("fullUrl"),
                        parent=node.get("parentShortId"))

    def categories(self, parent=None):
        tree = self._tree()
        if parent is None:
            return [self._to_category(n) for n in tree]
        wanted = self._short_id(parent)
        stack = list(tree)
        while stack:
            node = stack.pop()
            if node.get("shortId") == wanted:
                return [self._to_category(c) for c in node.get("children") or []]
            stack.extend(node.get("children") or [])
        raise StoreError(f"Barbora: no category '{parent}'")

    def category_tree(self, depth: int = 3):
        def walk(nodes, level):
            out = []
            for n in nodes:
                c = self._to_category(n)
                if level < depth:
                    c.children = walk(n.get("children") or [], level + 1)
                out.append(c)
            return out
        return walk(self._tree(), 1)

    def category(self, slug, limit=50, offset=0):
        short = self._short_id(slug)
        return self._listing(f"/v1/inventory/category/{short}", slug, limit, offset, "relevance")

    # -- cart -------------------------------------------------------------------

    def canonical_ids(self, ids):
        return {i: full_id(i) for i in ids}

    def _to_cart(self, data: dict) -> Cart:
        cart = data.get("cart") or data
        prices = (cart.get("summary") or {}).get("prices") or {}
        progress = (cart.get("summary") or {}).get("progressBar") or {}
        lines = [CartLine(id=i["id"], name=i.get("title"), qty=float(i.get("quantity") or 0),
                          price=round(i["price"] / i["quantity"], 2) if i.get("quantity") else None,
                          total=i.get("price"), replace=i.get("substitutesAllowed"),
                          in_stock=i.get("status") == "active" if i.get("status") else None)
                 for i in cart.get("items") or []]
        fees = {k: prices[src] for k, src in (("delivery", "deliveryFee"), ("packaging", "packagingFee"),
                                              ("small_cart", "smallCartFee")) if prices.get(src)} if lines else {}
        warnings = []
        minimum = progress.get("minimalSumToMakeOrder")
        if lines and minimum and (progress.get("currentProductSum") or 0) < minimum:
            warnings.append(f"Below Barbora's minimum order of {minimum:.2f} EUR")
        for line in lines:
            if line.in_stock is False:
                warnings.append(f"{line.id} {line.name}: not available")
        for adj in data.get("adjustments") or []:
            warnings.append(f"Barbora adjusted the cart: {adj.get('type')}")
        return Cart(store=self.id, lines=lines, subtotal=prices.get("productPriceWithTareAndDiscounts"), fees=fees,
                    total=prices.get("totalPrice"), warnings=warnings, url=f"{BASE}/cart",
                    replace_all={"fullyEnabled": True, "disabled": False}.get(cart.get("substitutesStatus")))

    def _price_guest(self, items: list[dict]) -> Cart:
        if not items:
            return Cart(store=self.id, warnings=["Not logged in: this cart is kept locally until `auth barbora login`"])
        cart = self._to_cart(self._send("POST", "/v1/guest-cart", {"items": items}))
        cart.warnings.append("Not logged in: this cart is kept locally until `auth barbora login`")
        return cart

    def cart(self):
        if self._logged_in():
            return self._to_cart(self._send("GET", "/v1/cart"))
        return self._price_guest(self.state.get("guest_items") or [])

    def cart_set(self, items):
        if not self._logged_in():
            current = {i["id"]: i for i in self.state.get("guest_items") or []}
            for item in items:
                pid = full_id(item.id)
                if item.qty <= 0:
                    current.pop(pid, None)
                else:
                    current[pid] = {"id": pid, "quantity": float(item.qty), "substitutesAllowed": item.replace}
            guest = list(current.values())
            self.state.update(guest_items=guest)
            return self._price_guest(guest)
        existing = {l.id: l for l in self.cart().lines}
        for item in items:
            pid = full_id(item.id)
            if item.qty <= 0:
                if pid in existing:
                    self._send("DELETE", f"/v1/cart/item/{pid}")
                continue
            if pid in existing:
                self._send("PATCH", f"/v1/cart/item/{pid}", {"quantity": float(item.qty), "substitutesAllowed": item.replace})
            else:
                self._send("POST", "/v1/cart/item", {"id": pid, "quantity": float(item.qty)})
                self._send("PATCH", f"/v1/cart/item/{pid}", {"substitutesAllowed": item.replace})
        return self.cart()

    def cart_clear(self):
        if not self._logged_in():
            self.state.update(guest_items=[])
            return self._price_guest([])
        self._send("DELETE", "/v1/cart/item?ignoreActive=false")
        return self.cart()

    # -- delivery ---------------------------------------------------------------

    def slots(self, date=None):
        self.require_login()
        grid = self._send("GET", "/v1/timeslot")
        out = []
        for day in grid.get("days") or []:
            if date and day.get("id") != date:
                continue
            for hour in day.get("hours") or []:
                if hour.get("isUnavailable") or hour.get("available") is False:
                    continue
                start, end = _hour_bounds(day["id"], hour)
                out.append(Slot(id=f"{day['id']}:{hour['id']}", start=start, end=end, price=hour.get("price"),
                                method="courier"))
        return out

    def reserve(self, slot_id):
        self.require_login()
        day, _, hour_id = slot_id.partition(":")
        if not hour_id:
            raise StoreError(f"Barbora: bad slot id '{slot_id}', expected day:hour from `slots`")
        result = self._send("POST", "/v2/timeslot/reserve",
                            {"dayId": day, "timeslotId": hour_id.split("~")[0], "forceChange": False})
        self.state.update(slot=slot_id)
        selected = result.get("selected") or {}
        seconds = result.get("reservationExpiration")
        expires = (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).isoformat(timespec="seconds") if seconds else None
        start, end = _hour_bounds(day, selected) if selected.get("hour") else (None, None)
        return Reservation(id=str(selected.get("id") or hour_id), slot_id=slot_id, expires_at=expires, start=start, end=end)

    # -- ordering ---------------------------------------------------------------

    def place_order(self, items, slot_id=None, payment=None, dry_run=False, **options):
        """Cart and slot over the API. With `card-on-delivery` the order is submitted over the API too
        (pay the courier); any other payment hands over to barbora.ee/checkout before anything is submitted."""
        self.require_login()
        slot_id = slot_id or self.state.get("slot")
        if not slot_id:
            raise StoreError("Barbora: pick a delivery slot first (`groceries slots barbora`, then pass --slot)")
        payment = payment or self.config.get("BARBORA_PAYMENT")
        submit = payment == "card-on-delivery"
        if dry_run:
            return {"dry_run": True, "store": self.id, "items": format_items(items), "slot": slot_id,
                    "would": ["replace the server cart with these items and substitution flags", f"reserve slot {slot_id}",
                              "submit the order, paid by card on delivery" if submit else "hand over to the browser to confirm and pay"]}
        cart = self.cart_replace(items)
        reservation = self.reserve(slot_id)
        if not submit:
            step = BrowserStep(why="Confirm and pay on Barbora's checkout page: cart and delivery slot are already set. "
                                   "(Use --payment card-on-delivery to submit over the API instead.)",
                               url=f"{BASE}/checkout", next="groceries orders barbora list")
            return {"store": self.id, "cart": cart.to_dict(), "reservation": reservation.to_dict(), "payment": step.to_dict()}
        placed = self._send("POST", "/v1/cart/submit", {
            "paymentMethodInformation": {"paymentReference": "CARDONDELIVERY", "provider": "BARBORA",
                                         "name": "CARDONDELIVERY", "isInvoiceRequired": False},
            "agreeWithTermsAndConditions": True})
        order_id = placed.get("orderId")
        warnings = []
        try:
            self._send("POST", "/v1/payments/barbora/initiate", {
                "orderId": order_id, "additionId": placed.get("additionId"), "amount": placed.get("price"),
                "currency": "EUR", "type": "CARD", "method": "cardOnDelivery", "isInvoiceRequired": False})
        except StoreError as e:
            warnings.append(f"Order {order_id} was created but confirming card-on-delivery failed ({e}); "
                            f"finish it on {BASE}/account/orders")
        order = Order(store=self.id, id=str(order_id), total=placed.get("price"), payment_status="card on delivery",
                      delivery_start=reservation.slot_id)
        return {"store": self.id, "order": order.to_dict(), "cart": cart.to_dict(), "warnings": warnings}

    def cards(self):
        """Payment methods offered to this account, as ids `place_order --payment` accepts."""
        self.require_login()
        out = []
        for group in self._send("GET", "/v1/payments/methods").get("types") or []:
            for provider in group.get("providers") or []:
                for method in provider.get("methods") or []:
                    key = (group.get("type"), provider.get("provider"), method)
                    if key == ("CARD", "BARBORA", "cardOnDelivery"):
                        out.append(Card(id="card-on-delivery", label="Card on delivery (no browser step)"))
                    elif key == ("CARD", "EVERYPAY", "scheme"):
                        out.append(Card(id="card", label="Card online via EveryPay (browser)"))
                    elif group.get("type") == "BANK":
                        out.append(Card(id=f"bank:{method}", label=f"Bank link {method} via {provider.get('provider')} (browser)"))
        return out

    def pay(self, order_id, card_id=None):
        return BrowserStep(why="Barbora payments (EveryPay card or bank link) happen in the browser.", url=f"{BASE}/checkout")

    # -- after the order --------------------------------------------------------

    @staticmethod
    def _to_order(o: dict) -> Order:
        lines = [OrderLine(id=i.get("id"), name=i.get("name"), qty=float(i.get("quantity") or 0), price=i.get("price"))
                 for i in o.get("items") or [] if i.get("id") != PACKAGING_FEE_ID]
        return Order(store="barbora", id=str(o.get("id")), status=o.get("orderStatus") or o.get("status"),
                     created=o.get("createdAt"), delivery_start=o.get("timeslotPeriodFrom"), delivery_end=o.get("timeslotPeriodTo"),
                     total=o.get("amount"), payment_status=o.get("paymentType"),
                     modifiable=o.get("isAdditionAvailable"), lines=lines)

    def orders(self, limit=10):
        self.require_login()
        data = self._send("GET", f"/v1/order?limit={limit}&offset=0")
        return [self._to_order(o) for o in data.get("items") or []]

    def order(self, order_id):
        self.require_login()
        return self._to_order(self._send("GET", f"/v1/order/{order_id}/information"))

    def _favorites_id(self) -> str:
        data = self._send("GET", "/v1/saved-cart/summary")
        rows = data if isinstance(data, list) else data.get("items") or []
        fav = next((r for r in rows if r.get("isFavorite")), None)
        if not fav:
            raise StoreError("Barbora: no favorites list found")
        return str(fav["id"])

    def favorites(self):
        self.require_login()
        fav = self._favorites_id()
        data = self._send("GET", f"/v1/saved-cart/{fav}/item?Offset=0&Limit={MAX_LIMIT}")
        return [to_product(i) for i in data.get("inventories") or data.get("items") or []]

    def favorite_add(self, product_id):
        self.require_login()
        self._send("POST", "/v1/saved-cart/favorite/item", {"id": full_id(product_id)})
        return {"store": self.id, "added": full_id(product_id)}

    def favorite_remove(self, product_id):
        self.require_login()
        fav = self._favorites_id()
        self._send("PATCH", f"/v1/saved-cart-item/{full_id(product_id)}/membership",
                   {"addToSavedCartIds": [], "removeFromSavedCartIds": [fav]})
        return {"store": self.id, "removed": full_id(product_id)}
