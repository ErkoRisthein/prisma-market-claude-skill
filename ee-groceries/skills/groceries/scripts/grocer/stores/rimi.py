"""Rimi (rimi.ee/epood): Laravel storefront with server-rendered HTML; this adapter does HTTP only.

`rimi_html` turns pages into JSON; this module fetches them and maps that JSON onto the
store-neutral records. The cart lives in the Laravel session (cookie jar + XSRF header), so it
works without login; logging in (browser, reCAPTCHA) attaches it to the account.
See docs/api/rimi.md.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

from ..auth import BrowserLogin
from ..models import BrowserStep, Cart, CartLine, Category, Location, Nutrition, Product, Reservation, SearchResult, Slot
from ..items import format_items
from ..units import snap_qty
from . import rimi_html
from .base import AuthRequired, Store, StoreError

BASE = "https://www.rimi.ee"
EPOOD = f"{BASE}/epood"
AJAX = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
SORT = {"relevance": "relevance", "price": "price-asc", "price-desc": "price-desc", "unit-price": "priceunit-asc"}
MAX_PAGE = 100


def to_product(data: dict) -> Product:
    price, regular = data.get("price"), data.get("regular_price")
    nutrition = data.get("nutrition")
    by_weight = data.get("sale_unit") == "kg"
    return Product(
        store="rimi", id=data["id"], name=data.get("name") or "", price=price, regular_price=regular,
        discount_pct=round((1 - price / regular) * 100) if price and regular else None,
        loyalty_price=data.get("loyalty_price"), unit_price=data.get("unit_price"),
        unit=data.get("unit_price_unit") or ("kg" if by_weight else None), pack_size=data.get("pack_size"),
        sold_by_weight=by_weight, qty_step=data.get("step") or 1.0,
        min_qty=data.get("min"), in_stock=data.get("available"), brand=data.get("brand"),
        category=data.get("category_code"), origin=data.get("origin"), url=data.get("url"),
        image=(data.get("images") or [None])[0] or data.get("image"),
        nutrition=Nutrition(per=nutrition.get("per", "100 g/ml").replace(" g/ml", "g"),
                            **{k: v for k, v in nutrition.items() if k != "per"}) if nutrition else None,
        ingredients=data.get("ingredients"))


class RimiStore(Store):
    id = "rimi"
    name = "Rimi"
    home_url = f"{EPOOD}/ee"
    notes = ["Minimum order 20.00 EUR", "Packing fee grows with the basket (1.19 EUR at 44 EUR, 3.99 EUR at 268 EUR seen)",
             "Home delivery 4.99 EUR, free from 69.99 EUR; express in 55 min 2.99 EUR extra; pickup free", "Rimi card (loyalty) prices shown as loyalty_price"]
    http_headers = {"Accept-Language": "et-EE,et;q=0.9"}
    browser_login = BrowserLogin(
        url=f"{EPOOD}/account/login",
        logged_in_js="fetch('/epood/api/v1/users/current/config?locale=ee', { credentials: 'include' })"
                     ".then((r) => r.json()).then((j) => j.is_guest === false)",
        cookie_urls=[BASE],
        hint="log in with Smart-ID or e-mail and password (1Password can fill it); an e-mailed code may follow",
        stay_on_hosts=["rimi.ee", "onrimi.net"])

    # -- session ----------------------------------------------------------------

    def _xsrf(self) -> str:
        token = self.http.cookie("XSRF-TOKEN")
        if not token:
            self.http.request("GET", f"{EPOOD}/api/v1/csrf-token", headers=AJAX)
            token = self.http.cookie("XSRF-TOKEN")
            if not token:
                raise StoreError("Rimi: could not start a session (no XSRF-TOKEN cookie)")
        return unquote(token)

    def _write(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        for attempt in range(2):
            resp = self.http.request(method, f"{EPOOD}{path}", params=query, json=body,
                                     headers={**AJAX, "X-XSRF-TOKEN": self._xsrf()})
            if resp.status in (419, 440) and attempt == 0:   # session or CSRF token expired: start over once
                self.http.request("GET", f"{EPOOD}/api/v1/csrf-token", headers=AJAX)
                continue
            if resp.status == 401:
                raise AuthRequired("Rimi: not logged in. Run `groceries auth rimi login` first.")
            if not resp.ok:
                raise StoreError(f"Rimi: {method} {path} answered HTTP {resp.status}: {resp.text[:200]}")
            self.http.save_cookies()
            return resp
        raise StoreError("Rimi: session expired and could not be renewed")

    def _ajax(self, path: str, **params) -> dict:
        for attempt in range(2):
            resp = self.http.request("GET", f"{EPOOD}{path}", params=params or None, headers=AJAX)
            if resp.status in (419, 440) and attempt == 0:   # 440 "Sessioon on aegunud": start a session, retry
                self.http.request("GET", f"{EPOOD}/api/v1/csrf-token", headers=AJAX)
                continue
            if not resp.ok:
                raise StoreError(f"Rimi: GET {path} answered HTTP {resp.status}: {resp.text[:160]}")
            self.http.save_cookies()
            return resp.json()
        raise StoreError("Rimi: session expired and could not be renewed")

    def _config(self) -> dict:
        return self._ajax("/api/v1/users/current/config", locale="ee")

    def require_login(self):
        if self._config().get("is_guest", True):
            raise AuthRequired("Rimi: not logged in. Run `groceries auth rimi login` first.")

    def auth_status(self):
        if self._config().get("is_guest", True):
            return {"store": self.id, "logged_in": False}
        greeting = self._ajax("/api/v1/users/current/greeting", locale="ee")
        return {"store": self.id, "logged_in": True, "name": greeting.get("userName")}

    # -- catalogue --------------------------------------------------------------

    def _listing(self, path: str, query: str, label: str, limit: int, offset: int) -> SearchResult:
        size = max(1, min(limit, MAX_PAGE))
        data = self._ajax(path, query=query, currentPage=offset // size + 1, pageSize=size)
        products = [to_product(c) for c in rimi_html.cards(data.get("products") or "")]
        products.sort(key=lambda p: p.in_stock is False)        # keep unavailable items, but last
        return SearchResult(store=self.id, query=label, total=None, products=products[:limit], offset=offset)

    def search(self, query, limit=10, offset=0, sort="relevance"):
        return self._listing("/ee/otsing", f"{query}:{SORT.get(sort, 'relevance')}", query, limit, offset)

    def _product(self, product_id: str) -> Product | None:
        resp = self.http.request("GET", f"{EPOOD}/ee/tooted/p/{product_id}", retries=1)
        if not resp.ok:
            return None
        data = rimi_html.product_page(resp.text)
        return to_product(data) if data.get("id") else None

    def products(self, ids):
        with ThreadPoolExecutor(max_workers=min(4, len(ids) or 1)) as pool:
            return [p for p in pool.map(self._product, ids) if p is not None]

    def images(self, product_id):
        resp = self.http.request("GET", f"{EPOOD}/ee/tooted/p/{product_id}", retries=1)
        return rimi_html.product_page(resp.text).get("images") if resp.ok else []

    def _tree(self) -> list[dict]:
        if not hasattr(self, "_tree_cache"):
            self._tree_cache = self._ajax("/api/v1/content/category-tree", locale="ee").get("categories") or []
        return self._tree_cache

    @staticmethod
    def _code(ref: str) -> str:
        return ref.rstrip("/").split("/")[-1]

    def _to_category(self, node: dict, parent: str | None) -> Category:
        return Category(store=self.id, id=self._code(node.get("url") or ""), name=node.get("name"),
                        slug=node.get("url"), parent=parent)

    def categories(self, parent=None):
        if parent is None:
            return [self._to_category(n, None) for n in self._tree()]
        wanted = self._code(parent)
        stack = list(self._tree())
        while stack:
            node = stack.pop()
            code = self._code(node.get("url") or "")
            if code == wanted:
                return [self._to_category(c, code) for c in node.get("descendants") or []]
            stack.extend(node.get("descendants") or [])
        raise StoreError(f"Rimi: no category '{parent}'")

    def category_tree(self, depth: int = 3):
        def walk(nodes, parent, level):
            out = []
            for n in nodes:
                c = self._to_category(n, parent)
                if level < depth:
                    c.children = walk(n.get("descendants") or [], c.id, level + 1)
                out.append(c)
            return out
        return walk(self._tree(), None, 1)

    def category(self, slug, limit=50, offset=0):
        code = self._code(slug)
        return self._listing(f"/ee/tooted/x/c/{code}", f":relevance:allCategories:{code}:assortmentStatus:inAssortment",
                             slug, limit, offset)

    def locations(self):
        city = self.config.profile().city or "Tallinn"
        html = self.http.get_text(f"{EPOOD}/ee/checkout/delivery/collect/stores/edit", params={"city": city})
        return [Location(id=s["code"], name=s["name"], kind="pickup", address=s["address"], price=0.0)
                for s in rimi_html.pickup_stores(html)]

    # -- cart -------------------------------------------------------------------

    def cart(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            side_f = pool.submit(self._ajax, "/cart/recalculated")
            extra_f = pool.submit(self._ajax, "/ee/checkout/cart/categories-and-summary")
            side, extra = side_f.result(), extra_f.result()
        data = rimi_html.cart(side.get("sideCart") or "", extra.get("categories"))
        lines = []
        for l in data["lines"]:
            qty = l["qty"] or 0
            lines.append(CartLine(id=l["id"], name=l["name"], qty=qty, total=l["total"],
                                  price=round(l["total"] / qty, 2) if l["total"] is not None and qty else None,
                                  replace=l["substitution_allowed"], note="gift" if l["gift"] else None))
        warnings = []
        if data["missing_to_minimum"]:
            warnings.append(f"{data['missing_to_minimum']:.2f} EUR short of Rimi's 20 EUR minimum order")
        fees = {"packaging": data["packaging_fee"]} if data["packaging_fee"] else {}
        return Cart(store=self.id, lines=lines, total=data["total"], fees=fees, warnings=warnings,
                    url=f"{EPOOD}/ee/checkout")

    def cart_set(self, items):
        for item in items:
            body = {"_method": "put", "product": item.id}
            if item.qty > 0:
                body["amount"] = f"{item.qty:g}"
            self._write("PUT", "/cart/change", body)
        for item in items:
            if item.qty > 0:
                sub = {"_method": "patch", "product": item.id}
                if item.replace:
                    sub["allow"] = "1"
                self._write("PATCH", "/cart/substitute/product", sub)
        self._ajax("/cart/refresh")
        cart = self.cart()
        actual = {l.id: l.qty for l in cart.lines}
        # Rimi snaps weight goods to its step but may round down (1.0 kg bananas -> 0.7 kg). Round up instead.
        short = [i for i in items if i.qty > 0 and 0 < actual.get(i.id, 0) < i.qty - 1e-9]
        if short:
            rules = {p.id: p for p in self.products([i.id for i in short])}
            resent = False
            for item in short:
                p = rules.get(item.id)
                if p and p.qty_step:
                    qty, _ = snap_qty(item.qty, p.qty_step, p.min_qty)
                    if qty > actual[item.id] + 1e-9:
                        self._write("PUT", "/cart/change", {"_method": "put", "product": item.id, "amount": f"{qty:g}"})
                        resent = True
            if resent:
                self._ajax("/cart/refresh")
                cart = self.cart()
                actual = {l.id: l.qty for l in cart.lines}
        for item in items:
            if item.qty > 0 and item.id not in actual:
                cart.warnings.append(f"{item.id}: Rimi did not add it (unavailable or unknown)")
            elif item.qty > 0 and abs(actual[item.id] - item.qty) > 1e-9:
                cart.warnings.append(f"{item.id}: quantity {item.qty:g} -> {actual[item.id]:g} (Rimi's step or limit)")
        return cart

    # -- delivery slots ---------------------------------------------------------

    def _form_post(self, path: str, data: dict) -> dict:
        resp = self.http.request("POST", f"{BASE}{path}" if path.startswith("/") else path, data=data, retries=0,
                                 headers={**AJAX, "X-XSRF-TOKEN": self._xsrf()})
        if resp.status == 401:
            raise AuthRequired("Rimi: not logged in. Run `groceries auth rimi login` first.")
        payload = {}
        try:
            payload = resp.json() if resp.body.strip() else {}
        except Exception:
            payload = {}
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if not resp.ok or errors:
            flat = [m for msgs in (errors or {}).values() for m in (msgs if isinstance(msgs, list) else [msgs])]
            raise StoreError(f"Rimi: {'; '.join(map(str, flat)) or f'HTTP {resp.status}: {resp.text[:160]}'}")
        self.http.save_cookies()
        return payload

    def _start_reservation(self) -> tuple[str, str]:
        """Tell Rimi how the order is delivered; returns (slot modal URL, method label).

        Pickup store from RIMI_PICKUP_STORE (works without login), else the account's saved home address."""
        pickup = self.config.get("RIMI_PICKUP_STORE")
        if pickup:
            city = self.config.profile().city or "Tallinn"
            page = self.http.get_text(f"{EPOOD}/ee/checkout/delivery/collect/stores/edit", params={"city": city})
            data = self._form_post("/epood/ee/checkout/delivery/collect/stores/update",
                                   {"_token": rimi_html.form_token(page) or "", "store": pickup})
            return data.get("reservationNextUrl") or "/epood/ee/checkout/reserve/edit/time-slots", f"pickup {pickup}"
        self.require_login()
        form = rimi_html.address_form(self.http.get_text(f"{EPOOD}/ee/checkout/reserve/home/user", headers=AJAX))
        if not form:
            raise StoreError("Rimi: no saved delivery address on the account (add one on rimi.ee, or set RIMI_PICKUP_STORE)")
        data = self._form_post(form["action"], {"_token": form["token"] or "", "saved_address": form["address_id"]})
        return data.get("reserveNext") or data.get("reservationNextUrl") or "/epood/ee/checkout/reserve/edit/time-slots", "home"

    def slots(self, date=None):
        modal_url, method = self._start_reservation()
        modal_url = modal_url if modal_url.startswith("http") else BASE + modal_url
        modal = self.http.get_text(modal_url, headers=AJAX)
        self.state.update(slot_modal=modal_url, slot_token=rimi_html.form_token(modal))
        shown = rimi_html.selected_date(modal)
        dates = [date] if date else rimi_html.slot_dates(modal)[:4]
        out = []
        for day in dates:
            html = modal if day == shown else self.http.get_text(modal_url, params={"date": day}, headers=AJAX)
            for s in rimi_html.time_slots(html, day):
                if s["available"]:
                    out.append(Slot(id=f"{day}:{s['id']}", start=s["start"], end=s["end"], price=s["price"],
                                    method=method, note=s["note"]))
        return out

    def reserve(self, slot_id):
        day, _, time_id = slot_id.partition(":")
        if not time_id:
            raise StoreError(f"Rimi: bad slot id '{slot_id}', expected date:time_id from `slots`")
        token = self.state.get("slot_token")
        if not token:
            self.slots(day)
            token = self.state.get("slot_token")
        self._form_post("/epood/ee/checkout/reserve/time-slots/choose", {"_token": token or "", "time_id": time_id})
        self.state.update(slot=slot_id)
        summary = rimi_html.reservation_summary(self._ajax("/api/v1/reservation", locale="ee").get("reservationWizardHtml"), day)
        left = summary["seconds_left"]
        expires = (datetime.now(timezone.utc) + timedelta(seconds=left)).isoformat(timespec="seconds") if left else None
        return Reservation(id=time_id, slot_id=slot_id, start=summary["start"], end=summary["end"], expires_at=expires)

    # -- ordering ---------------------------------------------------------------

    def place_order(self, items, slot_id=None, payment=None, dry_run=False, **options):
        """Cart, substitution flags and delivery slot over the API; payment on rimi.ee/checkout."""
        self.require_login()
        slot_id = slot_id or self.state.get("slot")
        if dry_run:
            return {"dry_run": True, "store": self.id, "items": format_items(items), "slot": slot_id,
                    "would": ["replace the cart with these items and substitution flags",
                              f"reserve slot {slot_id}" if slot_id else "no slot given: pick it at checkout",
                              "hand over to the browser to pay"]}
        cart = self.cart_replace(items)
        out = {"store": self.id, "cart": cart.to_dict()}
        if slot_id:
            out["reservation"] = self.reserve(slot_id).to_dict()
        why = ("Pay on Rimi's checkout page; cart and delivery slot are set." if slot_id
               else "Pick the delivery time and pay on Rimi's checkout page; the cart is ready.")
        out["payment"] = BrowserStep(why=why, url=f"{EPOOD}/ee/checkout").to_dict()
        return out

    def pay(self, order_id, card_id=None):
        return BrowserStep(why="Rimi payments (EveryPay card or bank link) happen in the browser.", url=f"{EPOOD}/ee/checkout")

    # -- favorites --------------------------------------------------------------

    def favorites(self):
        self.require_login()
        cats = rimi_html.favorite_categories(self._ajax("/ee/Konto/minu-lemmikud/personal-products/categories",
                                                        suggested=0, favorites=1))
        out, seen = [], set()
        for cat in cats:
            page = 0
            while page is not None and cat["url"]:
                data = self.http.get_json(BASE + cat["url"] if cat["url"].startswith("/") else cat["url"], headers=AJAX,
                                          params={"suggested": 0, "favorites": 1, "is_list_layout": 1, "currentPage": page})
                for c in rimi_html.cards(data.get("productsHtml") or ""):
                    if c["id"] not in seen:
                        seen.add(c["id"])
                        out.append(to_product(c))
                page = data.get("nextPage")
        return out

    def favorite_add(self, product_id):
        self.require_login()
        self._write("PUT", f"/favorite/product/{product_id}")
        return {"store": self.id, "added": product_id}

    def favorite_remove(self, product_id):
        self.require_login()
        self._write("DELETE", f"/favorite/product/{product_id}")
        return {"store": self.id, "removed": product_id}
